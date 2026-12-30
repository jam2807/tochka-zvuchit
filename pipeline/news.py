"""Конвейер новостей «Точка Звучит».

Запуск: python -m pipeline.news [--dry-run] [--force] [--cap 1|2]

Один запуск с хотя бы одним новым подходящим материалом:
RSS -> белый список рубрик -> стоп-слова -> /api/pipeline/check ->
главная тема + скользящий дайджест -> Piper TTS -> ffmpeg -> /api/pipeline/ingest ->
/api/pipeline/rebuild -> отчёт в журнал Worker.
"""

from __future__ import annotations

import argparse
import base64
import os
import shutil
import sys
import tempfile
import traceback
from collections import Counter
from pathlib import Path

from . import api, audio, capsules, config, editorial, speech


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _log(message: str) -> None:
    print(f"[news] {message}", flush=True)


def _log_err(message: str) -> None:
    print(f"[news] {message}", file=sys.stderr, flush=True)


def fetch_articles(now: int, rss_url: str | None = None) -> tuple[list[editorial.Article], str, list[str]]:
    """Получает статьи из RSS (с HTML-fallback). Возвращает (статьи, источник, ошибки)."""
    url = rss_url or config.RSS_URL
    errors: list[str] = []
    urls: list[tuple[str, str]] = [(url, "rss")]
    if config.RSS_FALLBACK_URL not in (url,):
        urls.append((config.RSS_FALLBACK_URL, "html"))

    for candidate, kind in urls:
        try:
            raw = api.http_get_bytes(candidate, timeout=35.0, attempts=3, headers={"Accept": "application/rss+xml, application/xml, text/xml, text/html;q=0.8"})
        except Exception as exc:
            errors.append(f"{candidate}: {exc}")
            continue
        if not raw or len(raw) < 100:
            errors.append(f"{candidate}: пустой ответ ({len(raw) if raw else 0} байт)")
            continue
        # Сначала пробуем как RSS независимо от вида URL.
        try:
            articles = editorial.parse_rss(raw)
            if articles:
                return articles, candidate, errors
            errors.append(f"{candidate}: RSS не содержит item")
        except Exception as exc:
            errors.append(f"{candidate}: RSS не разобран ({type(exc).__name__})")
        # Затем — как HTML-страницу со ссылками на статьи.
        try:
            text = raw.decode("utf-8", errors="replace")
            articles = editorial.parse_html(text, now=now)
            if articles:
                return articles, candidate + " (html)", errors
            errors.append(f"{candidate}: HTML не содержит ссылок на статьи")
        except Exception as exc:
            errors.append(f"{candidate}: HTML не разобран ({type(exc).__name__})")

    raise RuntimeError("Не удалось получить новости: " + "; ".join(errors[-4:]))


def _reject_summary(rejected: list[dict]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for r in rejected:
        reason = str(r.get("reason") or "unknown")
        counts[reason.split(":", 1)[0]] += 1
    return dict(counts.most_common())


def _preview(text: str, limit: int = 180) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def _print_results(eligible: list[editorial.Article], rejected: list[dict], plan: dict) -> None:
    _log(f"Подходящих материалов: {len(eligible)}; отклонено: {len(rejected)} {_reject_summary(rejected)}")
    for art in eligible[:12]:
        _log(f"  + [{art.rubric_label}] {art.title}")
    if len(eligible) > 12:
        _log(f"  … ещё {len(eligible) - 12}")
    main = plan.get("main")
    if main:
        text = capsules.build_main_text(main)
        _log(f"Главная тема: [{main.rubric_label}] {main.title} ({len(text)} знаков)")
        _log(f"  текст: {_preview(text)}")
    else:
        _log("Главная тема: нет нового подходящего материала")
    digest = plan.get("digest") or []
    if digest:
        text = capsules.build_digest_text(digest)
        _log(f"Дайджест ({len(digest)} тем, {len(text)} знаков):")
        for art in digest:
            _log(f"  • [{art.rubric_label}] {art.title}")
    else:
        _log(f"Дайджест: не собирается ({plan.get('digest_skip_reason') or 'нет тем'})")


def _build_capsule(
    *,
    job: dict,
    now: int,
    work_root: Path,
) -> dict:
    """Озвучивает и собирает одну капсулу. Возвращает payload для ingest."""
    kind = job["kind"]
    meta = job["meta"]
    text = job["text"]
    key = job["key"]
    cid = capsules.make_capsule_id(kind, key, now)

    work = Path(tempfile.mkdtemp(prefix=f"{cid}_", dir=str(work_root)))
    try:
        voice_wav = work / "voice.wav"
        synth = speech.synthesize(
            text,
            out_path=voice_wav,
            work_dir=work,
            normalize=False,
        )
        m4a = work / "capsule.m4a"
        audio.build_capsule_audio(voice_wav, m4a)
        qa = audio.qa_capsule(m4a)
        raw = m4a.read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        payload = {
            "id": cid,
            **meta,
            "text": text,
            "duration": round(float(qa["duration"]), 3),
            "voice": synth["voice"],
            "audioBase64": "data:audio/mp4;base64," + b64,
        }
        return {
            "payload": payload,
            "id": cid,
            "kind": kind,
            "title": meta["title"],
            "duration": payload["duration"],
            "bytes": len(raw),
            "chars": len(text),
            "voice": synth["voice"],
            "fallbackVoice": bool(synth.get("fallbackUsed")),
            "link": meta.get("link"),
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run(args: argparse.Namespace) -> int:
    now = config.now_epoch()
    source_url = args.rss_url or config.RSS_URL
    articles, used_source, fetch_errors = fetch_articles(now, args.rss_url)
    for err in fetch_errors:
        _log_err(f"Предупреждение при получении ленты: {err}")
    _log(f"Лента: {used_source}; материалов: {len(articles)}")

    eligible, rejected = editorial.filter_eligible(articles, now, max_age_sec=int(args.hours * 3600))
    _log(f"Редакционный фильтр: подходит {len(eligible)}, отклонено {len(rejected)} {_reject_summary(rejected)}")

    if args.dry_run:
        new_guids = {a.guid for a in eligible}
        plan = editorial.choose_capsule_plan(eligible, new_guids, None)
        _print_results(eligible, rejected, plan)
        _log("Dry-run: запросы к API, озвучка и загрузка не выполнялись.")
        return 0

    eligible_guids = [a.guid for a in eligible]
    if not eligible_guids:
        _log("Нет подходящих материалов для эфира.")
        try:
            api.report("Новости: подходящих материалов в ленте нет", source="news", level="warn", data={"total": len(articles), "rejected": _reject_summary(rejected)})
        except Exception:
            pass
        return 0

    check = api.check(eligible_guids)
    if not check.get("ok"):
        raise RuntimeError("API /pipeline/check вернул ok=false")
    seen_new = set(str(g) for g in (check.get("new") or []))
    recent = list(check.get("recent") or [])
    new_guids = seen_new & set(eligible_guids)
    _log(f"Проверка Worker: новых подходящих материалов — {len(new_guids)}")

    force = bool(args.force)
    if force:
        _log("Режим --force: собираю капсулы даже без новых материалов и без проверки повтора дайджеста.")
        plan_guids = set(eligible_guids)
        plan_recent = None
    else:
        plan_guids = new_guids
        plan_recent = recent

    if not plan_guids:
        _log("Новых подходящих материалов нет — капсулы не собираем.")
        return 0

    plan = editorial.choose_capsule_plan(eligible, plan_guids, plan_recent)
    _print_results(eligible, rejected, plan)

    jobs: list[dict] = []
    main = plan.get("main")
    digest = plan.get("digest") or []

    if main is not None:
        jobs.append(
            {
                "kind": "main",
                "key": main.guid,
                "meta": capsules.main_capsule_meta(main),
                "text": capsules.build_main_text(main),
            }
        )
    if digest:
        jobs.append(
            {
                "kind": "digest",
                "key": "|".join(a.guid for a in digest),
                "meta": capsules.digest_capsule_meta(digest),
                "text": capsules.build_digest_text(digest),
            }
        )
    if args.cap and len(jobs) > int(args.cap):
        jobs = jobs[: int(args.cap)]
    if not jobs:
        _log("Нет капсул для сборки в этом запуске.")
        return 0

    work_root = config.cache_dir() / "work"
    work_root.mkdir(parents=True, exist_ok=True)
    built: list[dict] = []
    failed: list[dict] = []
    for job in jobs:
        try:
            _log(f"Собираю {job['kind']}: {job['meta']['title']}")
            item = _build_capsule(job=job, now=now, work_root=work_root)
            built.append(item)
            _log(
                f"  готово: id={item['id']}, голос={item['voice']}, "
                f"длительность={item['duration']:.1f} с, размер={item['bytes']} байт, знаков={item['chars']}"
            )
        except Exception as exc:
            reason = f"{job['kind']}: {type(exc).__name__}: {str(exc)[:300]}"
            failed.append({"kind": job["kind"], "error": reason})
            _log_err(f"  ошибка сборки {reason}")
            traceback.print_exc(file=sys.stderr)

    if not built:
        raise RuntimeError("Ни одну капсулу не удалось собрать: " + "; ".join(f["error"] for f in failed))

    payloads = [item["payload"] for item in built]
    ingest = api.ingest(payloads)
    stored = ingest.get("stored") or []
    stored_ids = {str(s.get("id")) for s in stored if isinstance(s, dict)}
    missing = [item["id"] for item in built if item["id"] not in stored_ids]
    if missing:
        raise RuntimeError(f"Worker не подтвердил загрузку капсул: {', '.join(missing)}")
    _log(f"Загружено капсул: {len(stored)}")

    rebuild = api.rebuild(24)
    if not rebuild.get("ok"):
        raise RuntimeError("API /pipeline/rebuild вернул ok=false")
    rb = rebuild.get("rebuild") or {}
    _log(f"Расписание пересобрано: сегментов {rb.get('built')}, капсул в эфире {rb.get('capsulesAvailable')}, музыкальных треков {rb.get('musicTracks')}")

    summary = {
        "source": used_source,
        "articles": len(articles),
        "eligible": len(eligible),
        "new": len(new_guids),
        "force": force,
        "capsules": [
            {
                "id": item["id"],
                "kind": item["kind"],
                "title": item["title"],
                "duration": item["duration"],
                "bytes": item["bytes"],
                "voice": item["voice"],
                "fallbackVoice": item["fallbackVoice"],
            }
            for item in built
        ],
        "failed": failed,
        "digestSkipReason": plan.get("digest_skip_reason"),
        "rebuild": {
            "built": rb.get("built"),
            "capsulesAvailable": rb.get("capsulesAvailable"),
            "musicTracks": rb.get("musicTracks"),
        },
    }
    msg = "Новости: в эфир добавлено " + ", ".join(f"{item['kind']} «{item['title'][:70]}» ({item['duration']:.0f} с)" for item in built)
    if failed:
        msg += f"; ошибок: {len(failed)}"
    api.report(msg[:400], source="news", level="warn" if failed else "info", data=summary)
    _log("Готово.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.news", description="Конвейер новостей «Точка Звучит»")
    p.add_argument("--dry-run", action="store_true", help="только показать редакционный отбор, без API и озвучки")
    p.add_argument("--force", action="store_true", help="собрать капсулы даже без новых материалов и без дедупликации дайджеста")
    p.add_argument("--cap", type=int, choices=(1, 2), default=2, help="максимум капсул за запуск (по умолчанию 2: главная + дайджест)")
    p.add_argument("--hours", type=float, default=36.0, help="максимальный возраст материала в часах (по умолчанию 36)")
    p.add_argument("--rss-url", default=None, help="переопределить URL RSS (для отладки)")
    return p


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except api.ApiError as exc:
        _log_err(f"Ошибка API: {exc}")
        api.report(f"Конвейер новостей: ошибка API — {str(exc)[:300]}", source="news", level="error")
        return 1
    except Exception as exc:
        _log_err(f"Критическая ошибка: {type(exc).__name__}: {exc}")
        traceback.print_exc(file=sys.stderr)
        api.report(f"Конвейер новостей: {type(exc).__name__} — {str(exc)[:280]}", source="news", level="error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
