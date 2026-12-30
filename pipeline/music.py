"""Музыкальный конвейер «Точка Звучит» на Jamendo.

Подкоманды:
  python -m pipeline.music ingest [--limit N] [--target N] [--manifest PATH] [--dry-run]
  python -m pipeline.music publish [--skip-upload] [--manifest PATH]

ingest ищет треки с лицензиями CC0 / CC-BY (скачивание разрешено автором),
проверяет длительность, скачивает mp3, нормализует в AAC 96k stereo, проверяет QA
и обновляет public/music/manifest.json. Аудио в Git не коммитится: файлы остаются
в public/media/music только на машине/раннере до загрузки в KV Worker.

publish загружает недостающие аудиофайлы в KV Worker и только после этого
публикует манифест (Worker пересобирает расписание).
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import sys
import traceback
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import api, audio, config

JAMENDO_API = "https://api.jamendo.com/v3.0/tracks/"
DEFAULT_TARGET = 250
MAX_LIBRARY_TRACKS = 280
DEFAULT_LIMIT = 30
MIN_DURATION = 90
MAX_DURATION = 420
MIN_DOWNLOAD_BYTES = 50_000

# Жанровые запросы Jamendo по частям суток. Вокал разрешён (в том числе английский),
# поэтому vocalinstrumental не ограничиваем.
QUERY_PLAN: dict[str, list[str]] = {
    "morning": ["pop", "indie", "folk", "acoustic", "classical", "soundtrack"],
    "day": ["electronic", "rock", "indie", "soundtrack", "lofi", "world", "hiphop", "reggae"],
    "evening": ["dance", "house", "funk", "soul", "blues", "rock", "synthwave"],
    "attention": ["jazz", "lounge", "chillout", "downtempo", "ambient", "classical"],
    "night": ["ambient", "chillout", "downtempo", "electronic", "classical"],
}

DAYPART_SHARE = {
    "morning": 0.20,
    "day": 0.28,
    "evening": 0.20,
    "attention": 0.20,
    "night": 0.12,
}

SPEED_ENERGY = {
    "verylow": 0.2,
    "low": 0.35,
    "medium": 0.55,
    "high": 0.75,
    "veryhigh": 0.9,
}

EXCLUDED_WORDS = (
    "podcast",
    "audiobook",
    "audio book",
    "spoken word",
    "spokenword",
    "karaoke",
    "sample pack",
    "sound effect",
    "sound effects",
    "white noise",
    "asmr",
    "hypnosis",
    "ringtone",
    "jingle",
)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _log(message: str) -> None:
    print(f"[music] {message}", flush=True)


def _log_err(message: str) -> None:
    print(f"[music] {message}", file=sys.stderr, flush=True)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_manifest(path: str | os.PathLike[str] | None = None) -> dict:
    p = Path(path) if path else config.MANIFEST_PATH
    if not p.is_file():
        return {"version": 1, "updatedAt": None, "tracks": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Не удалось прочитать манифест {p}: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
        raise RuntimeError(f"Некорректный манифест {p}: нужен объект с массивом tracks")
    data.setdefault("version", 1)
    data.setdefault("updatedAt", None)
    return data


def save_manifest(manifest: dict, path: str | os.PathLike[str] | None = None) -> Path:
    p = Path(path) if path else config.MANIFEST_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "version": 1,
        "updatedAt": manifest.get("updatedAt") or _utc_now_iso(),
        "tracks": list(manifest.get("tracks") or []),
    }
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return p


# ---------------------------------------------------------------------------
# Лицензии и метаданные Jamendo
# ---------------------------------------------------------------------------


def parse_license(url: str) -> tuple[str, str] | None:
    """Возвращает (подпись, нормализованный URL) только для CC0 и CC-BY.

    NC / ND / SA и неизвестные лицензии отклоняются.
    """
    raw = (url or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if "publicdomain/zero" in low:
        return "CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"
    m = re.search(r"creativecommons\.org/licenses/([a-z-]+)/(\d+\.\d+)", low)
    if not m:
        return None
    kind, version = m.group(1), m.group(2)
    if kind != "by":
        return None
    return f"CC BY {version}", f"https://creativecommons.org/licenses/by/{version}/"


def _clean_text(value: Any, limit: int = 200) -> str:
    s = html.unescape(str(value or ""))
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _track_id(jamendo_id: Any) -> str:
    digits = re.sub(r"\D", "", str(jamendo_id or ""))
    return f"jm_{digits}" if digits else ""


def _is_licensed_track(track: dict) -> bool:
    """Оставляет в библиотеке только лицензированные треки Jamendo."""
    if not isinstance(track, dict):
        return False
    if str(track.get("source") or "") != "Jamendo":
        return False
    if parse_license(str(track.get("licenseUrl") or "")) is None:
        return False
    return bool(track.get("id") and track.get("file") and track.get("title"))


def _has_excluded_words(*texts: Any) -> bool:
    joined = " ".join(str(t or "").lower() for t in texts)
    return any(word in joined for word in EXCLUDED_WORDS)


def _valid_duration(value: Any) -> float | None:
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return None
    if MIN_DURATION <= duration <= MAX_DURATION:
        return duration
    return None


def _candidate_from_jamendo(item: dict, *, daypart: str, query_tag: str) -> dict | None:
    """Превращает элемент ответа Jamendo в кандидата или возвращает None."""
    if not isinstance(item, dict):
        return None
    if not item.get("audiodownload_allowed"):
        return None
    download_url = str(item.get("audiodownload") or "").strip()
    if not download_url.startswith(("http://", "https://")):
        return None
    license_info = parse_license(str(item.get("license_ccurl") or ""))
    if license_info is None:
        return None
    duration = _valid_duration(item.get("duration"))
    if duration is None:
        return None
    title = _clean_text(item.get("name"), 160)
    artist = _clean_text(item.get("artist_name"), 120)
    if len(title) < 2 or len(artist) < 1:
        return None
    tid = _track_id(item.get("id"))
    if not tid:
        return None
    musicinfo = item.get("musicinfo") if isinstance(item.get("musicinfo"), dict) else {}
    tags = musicinfo.get("tags") if isinstance(musicinfo.get("tags"), dict) else {}
    raw_genres = tags.get("genres") if isinstance(tags.get("genres"), list) else []
    genres: list[str] = []
    for g in [*raw_genres, query_tag]:
        gg = _clean_text(g, 40).lower()
        if gg and gg not in genres:
            genres.append(gg)
    if _has_excluded_words(title, artist, " ".join(str(x) for x in raw_genres), query_tag):
        return None
    license_label, license_url = license_info
    jam_id = re.sub(r"\D", "", str(item.get("id") or "")) or str(item.get("id"))
    source_url = str(item.get("shareurl") or "").strip()
    if not source_url.startswith(("http://", "https://")):
        source_url = f"https://www.jamendo.com/track/{jam_id}"
    energy = SPEED_ENERGY.get(str(musicinfo.get("speed") or "").lower())
    return {
        "id": tid,
        "jamendoId": jam_id,
        "title": title,
        "artist": artist,
        "album": _clean_text(item.get("album_name"), 160),
        "duration": round(duration, 1),
        "daypart": daypart,
        "genres": genres[:6],
        "energy": energy,
        "source": "Jamendo",
        "sourceUrl": source_url,
        "license": license_label,
        "licenseUrl": license_url,
        "downloadUrl": download_url,
    }


def _jamendo_fetch(client_id: str, *, tag: str, daypart: str, limit: int = 100, offset: int = 0) -> list[dict]:
    params = [
        ("client_id", client_id),
        ("format", "json"),
        ("limit", str(max(1, min(200, int(limit))))),
        ("offset", str(max(0, int(offset)))),
        ("order", "popularity_total"),
        ("tags", tag),
        ("durationbetween", f"{MIN_DURATION}_{MAX_DURATION}"),
        ("ccnc", "false"),
        ("ccnd", "false"),
        ("ccsa", "false"),
        ("audioformat", "mp32"),
        ("audiodlformat", "mp32"),
        ("include", "musicinfo licenses stats"),
    ]
    url = JAMENDO_API + "?" + urllib.parse.urlencode(params)
    # api.http_request не печатает query string (client_id остаётся в секрете).
    _, raw, _ = api.http_request(url, method="GET", timeout=30.0, attempts=2)
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        raise api.ApiError("Jamendo вернул не JSON") from None
    headers = data.get("headers") if isinstance(data, dict) else None
    if not isinstance(headers, dict) or headers.get("status") != "success":
        message = (headers or {}).get("error_message") if isinstance(headers, dict) else "неожиданный ответ"
        raise api.ApiError(f"Jamendo API: {str(message)[:200]}")
    results = data.get("results")
    out: list[dict] = []
    for item in results if isinstance(results, list) else []:
        cand = _candidate_from_jamendo(item, daypart=daypart, query_tag=tag)
        if cand is not None:
            out.append(cand)
    return out


def discover_candidates(client_id: str, *, per_tag_limit: int = 100) -> dict[str, list[dict]]:
    """Собирает кандидатов по жанровым запросам.

    Один и тот же трек может попасть в очереди нескольких частей суток (например,
    ambient подходит и для «Точки внимания», и для ночи). Дубликаты при выборе
    отсекаются по jamendoId, поэтому библиотека не повторяется.
    """
    by_daypart: dict[str, list[dict]] = {dp: [] for dp in QUERY_PLAN}
    for daypart, tags in QUERY_PLAN.items():
        seen: set[str] = set()
        for tag in tags:
            try:
                found = _jamendo_fetch(client_id, tag=tag, daypart=daypart, limit=per_tag_limit)
            except Exception as exc:  # noqa: BLE001 — один жанр не должен ломать весь поиск
                _log_err(f"  Jamendo «{tag}» ({daypart}): {type(exc).__name__}: {str(exc)[:180]}")
                continue
            added = 0
            for cand in found:
                key = cand["jamendoId"]
                if key in seen:
                    continue
                seen.add(key)
                by_daypart[daypart].append(cand)
                added += 1
            _log(f"  Jamendo «{tag}» → {daypart}: подходящих {len(found)}, новых {added}")
    return by_daypart


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------


def _download_candidate(cand: dict, *, raw_dir: Path) -> Path:
    raw_path = raw_dir / f"{cand['id']}.mp3"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    # Медленные/зависшие URL Jamendo не должны блокировать батч: быстро отказываемся и берём следующий трек.
    data = api.http_get_bytes(cand["downloadUrl"], timeout=35.0, attempts=2)
    if len(data) < MIN_DOWNLOAD_BYTES:
        raise RuntimeError(f"слишком маленький аудиофайл ({len(data)} байт)")
    tmp = raw_path.with_name(raw_path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, raw_path)
    return raw_path


def _process_candidate(cand: dict, *, music_dir: Path, raw_dir: Path) -> tuple[dict | None, dict | None]:
    """Скачивает, транскодирует и проверяет один трек. Возвращает (entry, failure)."""
    out_path = music_dir / f"{cand['id']}.m4a"
    raw_path: Path | None = None
    try:
        _log(f"  [{cand['daypart']}] {cand['artist']} — {cand['title']} ({cand['duration']} с, {cand['license']})")
        raw_path = _download_candidate(cand, raw_dir=raw_dir)
        audio.transcode_music(raw_path, out_path, target_lufs=-16.0, target_tp=-1.5)
        qa = audio.qa_music(out_path, min_duration=MIN_DURATION - 8, max_duration=MAX_DURATION + 8, target_lufs=-16.0)
        entry = _track_entry(cand, qa, _utc_now_iso())
        _log(f"    готово: {entry['id']} ({entry['duration']:.1f} с, {qa.get('lufs')} LUFS, {out_path.stat().st_size} байт)")
        return entry, None
    except Exception as exc:  # noqa: BLE001 — один трек не валит весь батч
        reason = f"{type(exc).__name__}: {str(exc)[:260]}"
        _log_err(f"    пропуск {cand['id']}: {reason}")
        try:
            if out_path.exists():
                out_path.unlink()
        except OSError:
            pass
        cand_id = cand["id"]
        title = cand["title"]
        artist = cand["artist"]
        return None, {"id": cand_id, "title": title, "artist": artist, "error": reason}
    finally:
        if raw_path is not None:
            try:
                raw_path.unlink()
            except OSError:
                pass


def _track_entry(cand: dict, qa: dict, added_at: str) -> dict:
    return {
        "id": cand["id"],
        "title": cand["title"],
        "artist": cand["artist"],
        "subtitle": cand["artist"],
        "file": f"{cand['id']}.m4a",
        "duration": round(float(qa["duration"]), 3),
        "bpm": None,
        "daypart": cand["daypart"],
        "genres": cand["genres"],
        "energy": cand["energy"],
        "lufs": qa.get("lufs"),
        "addedAt": added_at,
        "source": "Jamendo",
        "sourceUrl": cand["sourceUrl"],
        "license": cand["license"],
        "licenseUrl": cand["licenseUrl"],
        "jamendoId": cand["jamendoId"],
    }


def _pick_next(
    queues: dict[str, list[dict]],
    *,
    daypart_counts: dict[str, int],
    artist_counts: dict[str, int],
    target_total: int,
    blocked_ids: set[str],
    blocked_names: set[str],
) -> dict | None:
    """Выбирает следующего кандидата с учётом баланса частей суток и лимита на артиста."""
    shares = {dp: max(0.0, target_total * DAYPART_SHARE.get(dp, 0.2) - daypart_counts.get(dp, 0)) for dp in queues}
    for _ in range(sum(len(v) for v in queues.values()) + 1):
        # часть суток с максимальным дефицитом, где ещё есть кандидаты
        order = sorted((dp for dp, q in queues.items() if q), key=lambda dp: (-shares.get(dp, 0.0), dp))
        if not order:
            return None
        chosen = None
        for dp in order:
            q = queues[dp]
            while q:
                cand = q.pop(0)
                if cand["id"] in blocked_ids or cand["jamendoId"] in blocked_ids:
                    continue
                name_key = f"{cand['artist'].lower()} — {cand['title'].lower()}"
                if name_key in blocked_names:
                    continue
                if artist_counts.get(cand["artist"].lower(), 0) >= 2:
                    continue
                chosen = cand
                break
            if chosen is not None:
                break
        if chosen is None:
            return None
        return chosen
    return None


def cmd_ingest(args: argparse.Namespace) -> int:
    client_id = config.env("JAMENDO_CLIENT_ID")
    if not client_id:
        _log_err("Не задан JAMENDO_CLIENT_ID (GitHub Secrets → Actions).")
        return 2
    manifest_path = Path(args.manifest) if args.manifest else config.MANIFEST_PATH
    manifest = load_manifest(manifest_path)
    raw_tracks = [t for t in manifest.get("tracks", []) if isinstance(t, dict)]
    existing = [t for t in raw_tracks if _is_licensed_track(t)]
    removed_legacy = len(raw_tracks) - len(existing)
    target = max(1, min(int(args.target), MAX_LIBRARY_TRACKS))
    limit = max(1, min(int(args.limit), MAX_LIBRARY_TRACKS))
    if len(existing) >= target:
        _log(f"В библиотеке уже {len(existing)} лицензионных треков (цель {target}) — пополнение не требуется.")
        if removed_legacy:
            manifest["tracks"] = existing
            manifest["updatedAt"] = _utc_now_iso()
            save_manifest(manifest, manifest_path)
            _log(f"Удалены нелицензионные/старые треки: {removed_legacy}")
        return 0

    _log(
        f"Библиотека: лицензированных треков {len(existing)}, цель {target}, "
        f"добавить за запуск до {limit}; устаревших/AI-треков будет удалено: {removed_legacy}"
    )
    by_daypart = discover_candidates(client_id, per_tag_limit=int(args.per_tag_limit))
    total_found = sum(len(v) for v in by_daypart.values())
    _log(f"Кандидатов после фильтра лицензий/длительности/скачивания: {total_found}")
    if total_found == 0:
        _log_err("Jamendo не вернул подходящих кандидатов.")
        return 1

    daypart_counts: dict[str, int] = {}
    artist_counts: dict[str, int] = {}
    blocked_ids: set[str] = set()
    blocked_names: set[str] = set()
    for t in existing:
        dp = str(t.get("daypart") or "day")
        daypart_counts[dp] = daypart_counts.get(dp, 0) + 1
        artist = str(t.get("artist") or "").strip().lower()
        if artist:
            artist_counts[artist] = artist_counts.get(artist, 0) + 1
        if t.get("id"):
            blocked_ids.add(str(t["id"]))
        if t.get("jamendoId"):
            blocked_ids.add(str(t["jamendoId"]))
        blocked_names.add(f"{artist} — {str(t.get('title') or '').strip().lower()}")

    if args.dry_run:
        _log("Dry-run: показываю первых кандидатов без скачивания.")
        for dp, items in by_daypart.items():
            for c in items[:3]:
                _log(f"  [{dp}] {c['artist']} — {c['title']} ({c['duration']} с, {c['license']})")
        _log("Dry-run: изменения не вносились.")
        return 0

    music_dir = config.MUSIC_DIR
    raw_dir = config.cache_dir() / "music" / "raw"
    music_dir.mkdir(parents=True, exist_ok=True)

    # Сначала выбираем весь батч (баланс частей суток, лимит на артиста, без дублей),
    # затем скачиваем/транскодируем параллельно: сеть и ffmpeg не ждут друг друга.
    selected: list[dict] = []
    guard = 0
    while len(selected) < limit and len(existing) + len(selected) < target and guard < limit * 8 + 50:
        guard += 1
        cand = _pick_next(
            by_daypart,
            daypart_counts=daypart_counts,
            artist_counts=artist_counts,
            target_total=target,
            blocked_ids=blocked_ids,
            blocked_names=blocked_names,
        )
        if cand is None:
            break
        blocked_ids.add(cand["id"])
        blocked_names.add(f"{cand['artist'].lower()} — {cand['title'].lower()}")
        selected.append(cand)
        # Оптимистично учитываем квоты для следующих выборов; итог пересчитывается по факту.
        daypart_counts[cand["daypart"]] = daypart_counts.get(cand["daypart"], 0) + 1
        key = cand["artist"].lower()
        artist_counts[key] = artist_counts.get(key, 0) + 1

    new_entries: list[dict] = []
    failures: list[dict] = []
    workers = max(1, min(6, int(args.workers)))
    _log(f"Выбрано к обработке: {len(selected)} трек(ов); параллельных обработчиков: {workers}")
    if workers == 1 or len(selected) <= 1:
        results = [_process_candidate(c, music_dir=music_dir, raw_dir=raw_dir) for c in selected]
    else:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tzmusic") as pool:
            results = list(pool.map(lambda c: _process_candidate(c, music_dir=music_dir, raw_dir=raw_dir), selected))
    for entry, failure in results:
        if entry is not None:
            new_entries.append(entry)
        if failure is not None:
            failures.append(failure)

    if new_entries:
        now_iso = _utc_now_iso()
        manifest["version"] = 1
        manifest["updatedAt"] = now_iso
        manifest["tracks"] = existing + new_entries
        save_manifest(manifest, manifest_path)
        _log(
            f"Манифест обновлён: {manifest_path}; лицензионных треков {len(manifest['tracks'])} "
            f"(+{len(new_entries)}, удалено старых: {removed_legacy})"
        )
    elif removed_legacy and existing:
        # Если новых нет, но в манифесте остались только старые AI-треки — не публикуем пустоту.
        _log_err("Новые треки не добавлены — манифест не изменён (старые треки сохранены до первой удачной загрузки).")

    last_path = config.cache_dir() / "music" / "last_ingest.json"
    last_path.parent.mkdir(parents=True, exist_ok=True)
    last_path.write_text(
        json.dumps(
            {
                "at": _utc_now_iso(),
                "target": target,
                "limit": limit,
                "existing": len(existing),
                "added": len(new_entries),
                "removedLegacy": removed_legacy,
                "total": len(existing) + len(new_entries),
                "failures": failures,
                "entries": [
                    {"id": e["id"], "artist": e["artist"], "title": e["title"], "daypart": e["daypart"], "license": e["license"]}
                    for e in new_entries
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    try:
        api.report(
            f"Музыка: добавлено {len(new_entries)} лицензионных треков (всего {len(existing) + len(new_entries)} из цели {target})"
            + (f"; ошибок {len(failures)}" if failures else ""),
            source="music",
            level="warn" if failures and not new_entries else "info",
            data={
                "added": len(new_entries),
                "existing": len(existing),
                "total": len(existing) + len(new_entries),
                "target": target,
                "failures": len(failures),
            },
        )
    except Exception:
        pass

    if not new_entries:
        _log_err("Не удалось добавить ни одного трека с Jamendo.")
        return 1
    return 0


# ---------------------------------------------------------------------------
# publish (загрузка аудио в KV и POST манифеста в Worker)
# ---------------------------------------------------------------------------


def _upload_missing_audio(manifest: dict, music_dir: Path) -> tuple[list[str], list[str], list[str]]:
    """Загружает в KV Worker аудио треков, которых там ещё нет (или размер отличается)."""
    tracks = [t for t in manifest.get("tracks", []) if isinstance(t, dict)]
    info = api.music_check()
    remote: dict[str, dict] = {}
    for item in info.get("tracks") or []:
        if isinstance(item, dict) and item.get("id"):
            remote[str(item["id"])] = item
    uploaded: list[str] = []
    present: list[str] = []
    errors: list[str] = []
    for t in tracks:
        tid = str(t.get("id") or "").strip()
        if not tid:
            continue
        fname = str(t.get("file") or "").strip()
        if not fname:
            errors.append(f"{tid}: не указано имя файла")
            continue
        path = music_dir / fname
        local_size = path.stat().st_size if path.is_file() else None
        r = remote.get(tid)
        if r is not None and (local_size is None or r.get("size") == local_size):
            present.append(tid)
            continue
        if local_size is None:
            errors.append(f"{tid}: локальный файл {fname} отсутствует и в Worker его нет")
            continue
        data = path.read_bytes()
        resp = api.music_upload(tid, fname, t.get("duration"), base64.b64encode(data).decode("ascii"))
        if not resp.get("ok") or int(resp.get("bytes") or 0) != len(data):
            errors.append(f"{tid}: Worker вернул неожиданный ответ на загрузку аудио")
            continue
        uploaded.append(tid)
    return uploaded, present, errors


def cmd_publish(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest) if args.manifest else config.MANIFEST_PATH
    manifest = load_manifest(manifest_path)
    tracks = [t for t in manifest.get("tracks", []) if isinstance(t, dict)]
    if not tracks:
        _log_err("Манифест пуст — публиковать нечего.")
        return 1
    if not args.skip_upload:
        _log(f"Проверяю аудио в Worker: треков в манифесте {len(tracks)}")
        uploaded, present, errors = _upload_missing_audio(manifest, config.MUSIC_DIR)
        if uploaded:
            shown = ", ".join(uploaded[:12]) + ("…" if len(uploaded) > 12 else "")
            _log(f"Загружено аудио в KV: {len(uploaded)} ({shown})")
        if present:
            _log(f"Уже в KV: {len(present)}")
        if errors:
            for err in errors:
                _log_err(f"  {err}")
            _log_err("Публикация отменена: не все аудиофайлы доступны в Worker")
            return 1
    _log(f"Публикую манифест в Worker: {len(tracks)} трек(ов), updatedAt={manifest.get('updatedAt')}")
    resp = api.music(manifest)
    if not resp.get("ok"):
        raise RuntimeError("Worker вернул ok=false на публикацию манифеста")
    summary = resp.get("manifest") or {}
    _log(
        f"Worker принял манифест: треков {summary.get('trackCount')}, "
        f"суммарно {summary.get('totalMin')} мин; по частям суток: {summary.get('byDaypart')}"
    )
    rb = resp.get("rebuild") or {}
    if rb:
        if rb.get("error"):
            _log_err(f"Расписание не пересобрано: {rb.get('error')}")
        else:
            _log(f"Расписание пересобрано: сегментов {rb.get('built')}, треков {rb.get('musicTracks')}")
    api.report(
        f"Музыка: манифест опубликован, треков {summary.get('trackCount', len(tracks))}, минут {summary.get('totalMin', '?')}",
        source="music",
        level="info",
        data={"manifest": summary},
    )
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _add_manifest_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--manifest", default=None, help="путь к manifest.json (по умолчанию public/music/manifest.json)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m pipeline.music", description="Музыкальный конвейер «Точка Звучит»")
    sub = parser.add_subparsers(dest="command", required=True)

    ing = sub.add_parser("ingest", help="набрать лицензированные треки из Jamendo и обновить локальный манифест")
    ing.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="сколько треков добавить за запуск")
    ing.add_argument("--target", type=int, default=DEFAULT_TARGET, help="целевой размер библиотеки")
    ing.add_argument("--per-tag-limit", type=int, default=100, help="сколько результатов запрашивать на жанр")
    ing.add_argument("--workers", type=int, default=3, help="сколько треков скачивать и транскодировать параллельно (1..6)")
    ing.add_argument("--dry-run", action="store_true", help="только показать кандидатов, без скачивания")
    _add_manifest_arg(ing)
    ing.set_defaults(func=cmd_ingest)

    pub = sub.add_parser("publish", help="загрузить аудио в KV и отправить манифест в Worker")
    pub.add_argument("--skip-upload", action="store_true", help="не загружать аудио в KV (только для отладки)")
    _add_manifest_arg(pub)
    pub.set_defaults(func=cmd_publish)
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except api.ApiError as exc:
        _log_err(f"Ошибка API: {exc}")
        api.report(f"Музыка ({args.command}): ошибка API — {str(exc)[:280]}", source="music", level="error")
        return 1
    except Exception as exc:
        _log_err(f"Критическая ошибка: {type(exc).__name__}: {exc}")
        traceback.print_exc(file=sys.stderr)
        api.report(f"Музыка ({args.command}): {type(exc).__name__} — {str(exc)[:280]}", source="music", level="error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
