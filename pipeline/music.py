"""Музыкальный конвейер «Точка Звучит» на ACE-Step 1.5.

Подкоманды:
  python -m pipeline.music generate [--count N] [--dayparts all|morning,day,...]
                                    [--auto-bootstrap] [--duration 150] [--salt S]
                                    [--skip-generate] [--dry-run]
  python -m pipeline.music wait [--timeout 900] [--interval 10]
  python -m pipeline.music publish

generate генерирует треки (FLAC -> AAC 96k stereo), проверяет QA и обновляет
public/music/manifest.json. Публикация манифеста в Worker выполняется только
после коммита и проверки, что новые файлы уже доступны на Pages (wait).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import api, audio, config, prompts

DEFAULT_SPACES = "Kansasfan/Ace-Step-v1.5,Blursed/Ace-Step-v1.5"
DEFAULT_DURATION = 150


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


def _spaces() -> list[str]:
    raw = os.environ.get("TZ_ACESTEP_SPACES", DEFAULT_SPACES)
    return [s.strip() for s in raw.split(",") if s.strip()]


def _hf_token() -> str | None:
    return (os.environ.get("HF_TOKEN") or "").strip() or None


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
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return p


# ---------------------------------------------------------------------------
# ACE-Step generation
# ---------------------------------------------------------------------------


def build_acestep_payload(spec: dict, template: list | None = None) -> list:
    """Заполняет проверенный 49-аргументный payload Space по описанию трека."""
    if template is None:
        template = json.loads(config.ACESTEP_TEMPLATE_PATH.read_text(encoding="utf-8"))
    if not isinstance(template, list) or len(template) < 49:
        raise RuntimeError("Шаблон pipeline/acestep_payload.json повреждён (ожидается 49 аргументов)")
    payload = copy.deepcopy(template)
    payload[0] = payload[0] or "acestep-v15-turbo"
    payload[1] = "custom"
    payload[2] = ""
    payload[3] = "unknown"
    payload[4] = spec["prompt"]
    payload[5] = "[Instrumental]"
    payload[6] = int(spec["bpm"])
    payload[7] = spec["key"]
    payload[8] = "4"
    payload[10] = 8
    payload[11] = 7
    payload[12] = True
    payload[13] = "-1"
    payload[15] = int(spec["duration"])
    payload[16] = 1
    payload[30] = "flac"
    return payload


_AUDIO_EXTS = (".flac", ".wav", ".mp3", ".ogg", ".m4a")


def _find_audio_in_result(obj: Any) -> str | None:
    """Ищет в ответе gradio_client локальный путь или URL аудиофайла."""
    if isinstance(obj, str):
        s = obj.strip()
        if not s:
            return None
        low = s.lower()
        if low.startswith(("http://", "https://")):
            base = low.split("?", 1)[0]
            if base.endswith(_AUDIO_EXTS):
                return s
            return None
        if low.endswith(_AUDIO_EXTS) and Path(s).is_file():
            return s
        return None
    if isinstance(obj, dict):
        for key in ("path", "name", "url", "value"):
            if key in obj:
                found = _find_audio_in_result(obj[key])
                if found:
                    return found
        for value in obj.values():
            found = _find_audio_in_result(value)
            if found:
                return found
        return None
    if isinstance(obj, (list, tuple)):
        for item in obj:
            found = _find_audio_in_result(item)
            if found:
                return found
        return None
    return None


def _ensure_gradio():
    try:
        from gradio_client import Client  # type: ignore
    except Exception as exc:
        raise RuntimeError(
            "Не установлен gradio_client. Установите: pip install -r pipeline/requirements.txt"
        ) from exc
    return Client


def _generate_via_spaces(spec: dict, raw_path: Path, *, spaces: list[str], hf_token: str | None) -> dict:
    """Пробует Space по очереди, сохраняет FLAC в raw_path. Возвращает сводку."""
    Client = _ensure_gradio()
    payload = build_acestep_payload(spec)
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    for space in spaces:
        client = None
        try:
            _log(f"  ACE-Step: {space} (seed={spec.get('seed')}, {spec['duration']} с, {spec['bpm']} BPM)")
            client = Client(space, token=hf_token, verbose=False)
            result = client.predict(*payload, api_name="/generation_wrapper")
            found = _find_audio_in_result(result)
            if not found:
                raise RuntimeError("в ответе Space не найден аудиофайл")
            if found.lower().startswith(("http://", "https://")):
                data = api.http_get_bytes(found, timeout=300.0, attempts=2)
                if len(data) < 20_000:
                    raise RuntimeError(f"слишком маленький аудиофайл по URL ({len(data)} байт)")
                tmp = raw_path.with_name(raw_path.name + ".part")
                tmp.write_bytes(data)
                os.replace(tmp, raw_path)
            else:
                tmp = raw_path.with_name(raw_path.name + ".part")
                shutil.copyfile(found, tmp)
                os.replace(tmp, raw_path)
            info = audio.probe(raw_path)
            if info["duration"] < 8.0:
                raise RuntimeError(f"получен слишком короткий трек ({info['duration']:.1f} с)")
            return {"space": space, "file": str(raw_path), "duration": info["duration"]}
        except Exception as exc:  # noqa: BLE001 — пробуем следующий Space
            errors.append(f"{space}: {type(exc).__name__}: {str(exc)[:220]}")
            _log_err(f"  Space {space} не сработал: {type(exc).__name__}: {str(exc)[:220]}")
            try:
                if raw_path.exists() and raw_path.stat().st_size < 10_000:
                    raw_path.unlink()
            except OSError:
                pass
        finally:
            if client is not None:
                try:
                    close = getattr(client, "close", None)
                    if callable(close):
                        close()
                except Exception:
                    pass
    raise RuntimeError("ACE-Step недоступен: " + " | ".join(errors))


def _track_entry(spec: dict, qa: dict, generated_at: str) -> dict:
    return {
        "id": spec["id"],
        "title": spec["title"],
        "subtitle": spec["subtitle"],
        "file": f"{spec['id']}.m4a",
        "duration": round(float(qa["duration"]), 3),
        "bpm": int(spec["bpm"]),
        "daypart": spec["daypart"],
        "genres": list(spec["genres"]),
        "energy": spec["energy"],
        "lufs": qa.get("lufs"),
        "generatedAt": generated_at,
        "source": "ACE-Step 1.5",
        "license": "AI-generated (ACE-Step 1.5, MIT)",
        "prompt": spec["prompt"],
    }


# ---------------------------------------------------------------------------
# generate
# ---------------------------------------------------------------------------


def cmd_generate(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest) if args.manifest else config.MANIFEST_PATH
    music_dir = config.MUSIC_DIR
    raw_dir = config.cache_dir() / "music" / "raw"
    manifest = load_manifest(manifest_path)
    existing_tracks = [t for t in manifest.get("tracks", []) if isinstance(t, dict)]
    real_tracks = [t for t in existing_tracks if not str(t.get("id", "")).startswith("demo_")]

    day_iso = args.date or datetime.now(timezone.utc).date().isoformat()
    count = args.count
    duration = int(args.duration)
    salt = args.salt if args.salt is not None else os.environ.get("TZ_MUSIC_SALT", "")

    try:
        specs = prompts.plan_tracks(
            day_iso=day_iso,
            count=count,
            dayparts=args.dayparts,
            duration=duration,
            salt=salt,
            auto_bootstrap=bool(args.auto_bootstrap),
            existing_real_tracks=len(real_tracks),
        )
    except ValueError as exc:
        _log_err(str(exc))
        return 2

    _log(f"План: {len(specs)} трек(ов), длительность {duration} с, дата {day_iso}, соль «{salt or '—'}»")
    for spec in specs:
        _log(f"  • {spec['id']} | {spec['daypart']} | {spec['title']} | {spec['bpm']} BPM | {spec['key']}")

    if args.dry_run:
        for spec in specs:
            _log(f"    промпт: {spec['prompt']}")
        _log("Dry-run: генерация и запись манифеста не выполнялись.")
        return 0

    # Идемпотентность: уже опубликованный трек с тем же id не перегенерируем и
    # не перезаписываем (файлы на Pages кэшируются как immutable).
    existing_by_id = {str(t.get("id")): t for t in existing_tracks}
    skipped: list[dict] = []
    pending_specs: list[dict] = []
    for spec in specs:
        old = existing_by_id.get(spec["id"])
        old_file = music_dir / f"{spec['id']}.m4a"
        if old and old_file.is_file() and old_file.stat().st_size >= 12000:
            skipped.append(
                {
                    "id": spec["id"],
                    "daypart": spec["daypart"],
                    "title": spec["title"],
                    "reason": "already_in_library",
                }
            )
            _log(f"  Уже в библиотеке: {spec['id']} — пропускаю (для нового трека задайте другой --salt)")
        else:
            pending_specs.append(spec)

    if not pending_specs:
        _log("Все запланированные треки уже есть в библиотеке — генерация не требуется.")
        last_path = config.cache_dir() / "music" / "last_generation.json"
        last_path.parent.mkdir(parents=True, exist_ok=True)
        last_path.write_text(
            json.dumps(
                {
                    "at": _utc_now_iso(),
                    "dayIso": day_iso,
                    "salt": salt,
                    "requested": len(specs),
                    "generated": [],
                    "skipped": skipped,
                    "failures": [],
                    "manifestUpdatedAt": manifest.get("updatedAt"),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return 0

    if not args.skip_generate:
        _ensure_gradio()  # падаем сразу с понятной ошибкой, если пакета нет
        spaces = _spaces()
        if not spaces:
            _log_err("Список Space пуст (TZ_ACESTEP_SPACES)")
            return 2
        _log(f"ACE-Step Space: {', '.join(spaces)}; HF-токен: {'есть' if _hf_token() else 'нет (анонимно)'}")
    else:
        spaces = []
        _log("Режим --skip-generate: беру готовые FLAC из кэша.")

    music_dir.mkdir(parents=True, exist_ok=True)
    hf_token = _hf_token()
    generated: list[dict] = []
    failures: list[dict] = []
    report: list[dict] = []

    for spec in pending_specs:
        raw_path = raw_dir / f"{spec['id']}.flac"
        out_path = music_dir / f"{spec['id']}.m4a"
        try:
            if args.skip_generate:
                if not raw_path.is_file() or raw_path.stat().st_size < 20_000:
                    raise RuntimeError(f"нет готового FLAC: {raw_path}")
                gen_info: dict[str, Any] = {"space": "skip-generate", "file": str(raw_path)}
            else:
                if raw_path.exists():
                    try:
                        raw_path.unlink()
                    except OSError:
                        pass
                gen_info = _generate_via_spaces(spec, raw_path, spaces=spaces, hf_token=hf_token)
            _log(f"  Транскодирую {spec['id']} -> AAC 96k stereo…")
            audio.transcode_music(raw_path, out_path, target_lufs=-16.0, target_tp=-1.5)
            qa = audio.qa_music(out_path, min_duration=30.0, max_duration=600.0, target_lufs=-16.0)
            generated_at = _utc_now_iso()
            entry = _track_entry(spec, qa, generated_at)
            generated.append(entry)
            report.append(
                {
                    "id": spec["id"],
                    "daypart": spec["daypart"],
                    "title": spec["title"],
                    "space": gen_info.get("space"),
                    "duration": entry["duration"],
                    "bpm": entry["bpm"],
                    "lufs": entry["lufs"],
                    "bytes": out_path.stat().st_size,
                }
            )
            _log(
                f"  Готово: {entry['file']} ({entry['duration']:.1f} с, {entry['lufs']} LUFS, "
                f"{out_path.stat().st_size} байт)"
            )
        except Exception as exc:  # noqa: BLE001 — один трек не должен валить весь батч
            reason = f"{type(exc).__name__}: {str(exc)[:300]}"
            failures.append({"id": spec["id"], "daypart": spec["daypart"], "title": spec["title"], "error": reason})
            _log_err(f"  Не удалось: {spec['id']} — {reason}")
            try:
                if out_path.exists():
                    out_path.unlink()
            except OSError:
                pass

    if generated:
        now_iso = _utc_now_iso()
        # Обновляем/добавляем треки по id, сохраняя порядок старых.
        by_id = {t["id"]: t for t in generated}
        replaced = set()
        new_tracks: list[dict] = []
        for old in existing_tracks:
            oid = str(old.get("id"))
            if oid in by_id and oid not in replaced:
                new_tracks.append(by_id[oid])
                replaced.add(oid)
            else:
                new_tracks.append(old)
        for entry in generated:
            if entry["id"] not in replaced:
                new_tracks.append(entry)
        manifest["version"] = 1
        manifest["updatedAt"] = now_iso
        manifest["tracks"] = new_tracks
        save_manifest(manifest, manifest_path)
        _log(f"Манифест обновлён: {manifest_path} (треков: {len(new_tracks)}, новых: {len(generated)})")
    else:
        _log_err("Ни один из новых треков не сгенерирован — манифест не изменён.")

    last_path = config.cache_dir() / "music" / "last_generation.json"
    last_path.parent.mkdir(parents=True, exist_ok=True)
    last_info = {
        "at": _utc_now_iso(),
        "dayIso": day_iso,
        "salt": salt,
        "requested": len(specs),
        "pending": len(pending_specs),
        "generated": report,
        "skipped": skipped,
        "failures": failures,
        "manifestUpdatedAt": manifest.get("updatedAt"),
    }
    last_path.write_text(json.dumps(last_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if failures:
        try:
            api.report(
                f"Музыка: сгенерировано {len(generated)} из {len(pending_specs)} новых треков; пропущено уже готовых: {len(skipped)}; ошибок: {len(failures)}",
                source="music",
                level="warn" if generated else "error",
                data={"generated": report, "skipped": len(skipped), "failures": failures},
            )
        except Exception:
            pass
    if not generated:
        return 1
    return 0


# ---------------------------------------------------------------------------
# wait (проверка, что Pages уже отдаёт новые файлы и манифест)
# ---------------------------------------------------------------------------


def _manifest_is_live(assets_base: str, manifest: dict, local_music_dir: Path, stamp: str) -> tuple[bool, str]:
    url = f"{assets_base}/music/manifest.json?tz={stamp}"
    try:
        raw = api.http_get_bytes(url, timeout=20.0, attempts=1, headers={"Accept": "application/json"})
        remote = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return False, f"манифест ещё не обновлён: {type(exc).__name__}: {str(exc)[:120]}"
    if not isinstance(remote, dict) or not isinstance(remote.get("tracks"), list):
        return False, "удалённый манифест некорректен"
    if remote.get("updatedAt") != manifest.get("updatedAt"):
        return False, f"updatedAt на Pages: {remote.get('updatedAt')!r}, ожидается {manifest.get('updatedAt')!r}"
    remote_by_id = {str(t.get("id")): t for t in remote["tracks"] if isinstance(t, dict)}
    for local in manifest.get("tracks", []):
        if not isinstance(local, dict):
            continue
        rid = str(local.get("id"))
        rtrack = remote_by_id.get(rid)
        if not rtrack or rtrack.get("file") != local.get("file"):
            return False, f"в манифесте на Pages нет трека {rid}"
        if abs(float(rtrack.get("duration", 0)) - float(local.get("duration", 0))) > 0.01:
            return False, f"длительность {rid} на Pages отличается"
        fpath = local_music_dir / str(local.get("file"))
        if not fpath.is_file():
            return False, f"локально нет файла {fpath.name}"
        file_url = f"{assets_base}/media/music/{local.get('file')}?tz={stamp}"
        try:
            _, _, headers = api.http_request(file_url, method="HEAD", timeout=20.0, attempts=1, retry_statuses=())
        except api.ApiError as exc:
            if exc.status in (405, 501):
                # На всякий случай: если HEAD запрещён, проверяем полным GET.
                try:
                    body = api.http_get_bytes(file_url, timeout=30.0, attempts=1)
                    if len(body) != fpath.stat().st_size:
                        return False, f"размер {fpath.name} на Pages не совпадает"
                    continue
                except Exception as exc2:
                    return False, f"файл {fpath.name} ещё не доступен: {str(exc2)[:120]}"
            return False, f"файл {fpath.name} ещё не доступен: {str(exc)[:140]}"
        except Exception as exc:
            return False, f"файл {fpath.name}: {type(exc).__name__}: {str(exc)[:120]}"
        clen = headers.get("content-length")
        if clen is not None:
            try:
                if int(clen) != fpath.stat().st_size:
                    return False, f"размер {fpath.name} на Pages {clen} != {fpath.stat().st_size}"
            except ValueError:
                pass
    return True, "ok"


def cmd_wait(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest) if args.manifest else config.MANIFEST_PATH
    manifest = load_manifest(manifest_path)
    if not manifest.get("tracks"):
        _log_err("В манифесте нет треков — ждать нечего.")
        return 1
    if not manifest.get("updatedAt"):
        _log_err("В манифесте нет updatedAt — опубликуйте манифест после генерации.")
        return 1
    base = config.assets_base_url()
    timeout = max(10, int(args.timeout))
    interval = max(2, int(args.interval))
    deadline = time.monotonic() + timeout
    _log(f"Жду публикации на {base}: {len(manifest['tracks'])} трек(ов), таймаут {timeout} с")
    attempt = 0
    last_reason = ""
    while True:
        attempt += 1
        ok, reason = _manifest_is_live(base, manifest, config.MUSIC_DIR, f"{int(time.time())}-{attempt}")
        if ok:
            _log(f"Pages отдаёт новый манифест и все файлы (попытка {attempt}).")
            return 0
        last_reason = reason
        if time.monotonic() >= deadline:
            _log_err(f"Не дождались публикации за {timeout} с: {reason}")
            return 1
        if attempt == 1 or attempt % 6 == 0:
            _log(f"  ожидание… {reason}")
        time.sleep(interval)


# ---------------------------------------------------------------------------
# publish (POST манифеста в Worker)
# ---------------------------------------------------------------------------


def cmd_publish(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest) if args.manifest else config.MANIFEST_PATH
    manifest = load_manifest(manifest_path)
    tracks = [t for t in manifest.get("tracks", []) if isinstance(t, dict)]
    if not tracks:
        _log_err("Манифест пуст — публиковать нечего.")
        return 1
    if not args.skip_live_check:
        ok, reason = _manifest_is_live(config.assets_base_url(), manifest, config.MUSIC_DIR, f"{int(time.time())}")
        if not ok:
            _log_err(f"Публикация отменена: файлы/манифест ещё не на Pages ({reason})")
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

    gen = sub.add_parser("generate", help="сгенерировать треки и обновить локальный манифест")
    gen.add_argument("--count", type=int, default=None, help="сколько треков сгенерировать")
    gen.add_argument("--dayparts", default=None, help="all или список через запятую: morning,day,evening,attention,night")
    gen.add_argument("--duration", type=int, default=DEFAULT_DURATION, help="длительность трека в секундах (30..600)")
    gen.add_argument("--salt", default=None, help="соль для уникальности плана (по умолчанию TZ_MUSIC_SALT)")
    gen.add_argument("--date", default=None, help="дата плана YYYY-MM-DD (по умолчанию сегодня UTC)")
    gen.add_argument("--auto-bootstrap", action="store_true", help="при малой библиотеке сделать по 2 трека на все части суток")
    gen.add_argument("--skip-generate", action="store_true", help="не обращаться к Space, взять готовые FLAC из кэша")
    gen.add_argument("--dry-run", action="store_true", help="только показать план и промпты")
    _add_manifest_arg(gen)
    gen.set_defaults(func=cmd_generate)

    wait = sub.add_parser("wait", help="дождаться, пока Pages начнёт отдавать новый манифест и файлы")
    wait.add_argument("--timeout", type=int, default=900, help="таймаут ожидания в секундах")
    wait.add_argument("--interval", type=int, default=10, help="интервал опроса в секундах")
    _add_manifest_arg(wait)
    wait.set_defaults(func=cmd_wait)

    pub = sub.add_parser("publish", help="отправить манифест в Worker")
    pub.add_argument("--skip-live-check", action="store_true", help="не проверять доступность файлов на Pages (только для отладки)")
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
