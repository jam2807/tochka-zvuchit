"""Конвейер новостей «Точка Звучит».

Запуск: python -m pipeline.news [--dry-run] [--force] [--cap 6] [--no-llm]

Один запуск с новыми подходящими материалами:
RSS -> белый список рубрик -> стоп-слова -> /api/pipeline/check ->
полные лиды и контекст со страниц статей -> LLM-переписывание (главная тема —
диалог двух ведущих, дайджест — один ведущий; проверка фактов и откат) ->
edge-tts (резерв Silero → Piper) -> ffmpeg -> /api/pipeline/ingest -> /api/pipeline/rebuild.
"""

from __future__ import annotations

import argparse
import base64
import os
import shutil
import sys
import tempfile
import time
import traceback
from collections import Counter
from pathlib import Path

from . import api, audio, capsules, config, editorial, llm, newstext, speech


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
        turns = newstext.fallback_main_turns(title=main.title, lead=main.lead)
        turns = list(turns) + [{"speaker": "A", "text": capsules.PORTAL_OUTRO}]
        text = newstext.main_transcript(turns)
        _log(f"Главная тема (черновик без LLM): [{main.rubric_label}] {main.title} ({len(text)} знаков)")
        _log(f"  текст: {_preview(text)}")
    else:
        _log("Главная тема: нет нового подходящего материала")
    digest = plan.get("digest") or []
    if digest:
        items = newstext.fallback_digest_items([{"title": a.title, "lead": a.lead, "context": a.lead} for a in digest])
        text = newstext.build_digest_text(items, key="|".join(a.guid for a in digest))
        _log(f"Дайджест (черновик без LLM; {len(digest)} тем, {len(text)} знаков):")
        _log(f"  текст: {_preview(text)}")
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
        turns = job.get("turns")
        if turns:
            # Главная тема — диалог двух ведущих (реплики + финальная концовка).
            synth = speech.synthesize_dialogue(turns, out_path=voice_wav, work_dir=work)
        else:
            # Дайджест — один ведущий, весь текст одним вызовом (edge-tts читает абзац целиком).
            synth = speech.synthesize(text, out_path=voice_wav, work_dir=work)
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
            "engine": synth.get("engine"),
            "fallbackVoice": bool(synth.get("fallbackUsed")),
            "rewriteMode": job.get("rewriteMode"),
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
        _log("Режим --force: собираю капсулы из свежих материалов без проверки новых guid.")
        plan_guids = set(eligible_guids)
        plan_recent = None
    else:
        plan_guids = new_guids
        plan_recent = recent

    if not plan_guids:
        _log("Новых подходящих материалов нет — капсулы не собираем (старые продолжает крутить эфир).")
        return 0

    # 1. Отбираем темы до похода на сайт: главные темы (диалоги) и варианты дайджеста.
    new_articles = sorted(
        (a for a in eligible if a.guid in plan_guids),
        key=lambda a: (a.published_at,),
        reverse=True,
    )
    digest_variants = editorial.select_digest_variants(
        eligible,
        plan_recent,
        size=3,
        max_variants=max(0, int(args.digests)),
    )
    use_llm = (
        not bool(getattr(args, "no_llm", False))
        and config.env("TZ_NEWS_LLM", "1").strip().lower() not in ("0", "false", "off", "no")
    )
    cfg = llm.completion_config("news")
    _log(
        f"Новых материалов: {len(new_articles)}; план: главных тем (диалог) до {args.mains}, "
        f"дайджестов {len(digest_variants)}; "
        + (f"LLM: {cfg['provider']}/{cfg['model']}" if use_llm else "LLM выключен — детерминированный откат")
    )
    rewriter = newstext.NewsRewriter(use_llm=use_llm)

    # 2. Полный лид и контекст статьи за одну загрузку страницы. При ошибке — RSS-анонс.
    materials: dict[str, tuple[str, str]] = {}
    enriched: dict[str, editorial.Article] = {}

    def prepare(art: editorial.Article) -> editorial.Article:
        if art.guid in enriched:
            return enriched[art.guid]
        if art.guid in materials:
            lead, context = materials[art.guid]
        else:
            try:
                lead, context = editorial.fetch_article_material(art.link, max_chars=1800)
            except Exception as exc:  # noqa: BLE001 — страница недоступна, остаётся RSS
                lead, context = "", ""
                _log(f"  страница недоступна ({type(exc).__name__}), беру RSS-анонс: {art.title[:70]}")
            materials[art.guid] = (lead, context)
        updated = editorial.enrich_article_with_lead(art, lead)
        if not lead:
            _log(f"  страница недоступна, беру RSS-анонс: {art.title[:70]}")
        elif updated.source.endswith("+site"):
            _log(f"  полный лид со страницы: {art.title[:70]} ({len(updated.lead)} знаков, контекст {len(context)} знаков)")
        enriched[art.guid] = updated
        time.sleep(0.15)
        return updated

    def material_context(art: editorial.Article) -> str:
        lead, context = materials.get(art.guid, ("", ""))
        return context or lead or art.lead

    jobs: list[dict] = []
    for art in new_articles[: max(0, int(args.mains))]:
        full = prepare(art)
        turns, rewrite_mode = rewriter.main_turns(
            title=full.title,
            lead=full.lead,
            context=material_context(full),
        )
        # Концовка всегда добавляется детерминированно отдельной репликой; голос
        # чередуется с последней репликой диалога, чтобы не было двух реплик подряд.
        outro_speaker = "B" if turns and turns[-1].get("speaker") == "A" else "A"
        turns = list(turns) + [{"speaker": outro_speaker, "text": capsules.PORTAL_OUTRO}]
        meta = capsules.main_capsule_meta(full)
        clean = newstext.clean_title(full.title).rstrip(". ")
        if clean:
            meta["title"] = capsules.clip_text(clean, 230)
        jobs.append(
            {
                "kind": "main",
                "key": full.guid,
                "meta": meta,
                "text": newstext.main_transcript(turns),
                "turns": turns,
                "rewriteMode": rewrite_mode,
            }
        )
    for items in digest_variants:
        full_items = [prepare(a) for a in items]
        digest_sources = [
            {"title": a.title, "lead": a.lead, "context": material_context(a)}
            for a in full_items
        ]
        texts, rewrite_mode = rewriter.digest_items(digest_sources)
        key = "|".join(a.guid for a in full_items)
        meta = capsules.digest_capsule_meta(full_items)
        first_clean = newstext.clean_title(full_items[0].title).rstrip(". ")
        meta["title"] = capsules.clip_text("Дайджест: " + (first_clean or full_items[0].title), 230)
        jobs.append(
            {
                "kind": "digest",
                "key": key,
                "meta": meta,
                "text": newstext.build_digest_text(texts, key=key),
                "rewriteMode": rewrite_mode,
            }
        )
    if args.cap and len(jobs) > int(args.cap):
        jobs = jobs[: int(args.cap)]
    if not jobs:
        _log("Нет капсул для сборки в этом запуске.")
        return 0
    plan = {"digest_skip_reason": None if digest_variants else "no_new_digest_sets"}
    for j in jobs:
        _log(f"  капсула {j['kind']} ({j.get('rewriteMode')}): {j['meta']['title'][:90]} ({len(j['text'])} знаков)")
        _log(f"    {_preview(j['text'], 260)}")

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
                f"  готово: id={item['id']}, движок={item.get('engine')}, голос={item['voice']}, "
                f"переписывание={item.get('rewriteMode')}, длительность={item['duration']:.1f} с, "
                f"размер={item['bytes']} байт, знаков={item['chars']}"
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
                "engine": item.get("engine"),
                "fallbackVoice": item["fallbackVoice"],
                "rewriteMode": item.get("rewriteMode"),
            }
            for item in built
        ],
        "rewrite": dict(rewriter.stats),
        "failed": failed,
        "digestSkipReason": plan.get("digest_skip_reason"),
        "rebuild": {
            "built": rb.get("built"),
            "capsulesAvailable": rb.get("capsulesAvailable"),
            "musicTracks": rb.get("musicTracks"),
        },
    }
    msg = "Новости: в эфир добавлено " + ", ".join(f"{item['kind']} «{item['title'][:70]}» ({item['duration']:.0f} с)" for item in built)
    if rewriter.stats.get("fallback"):
        msg += f"; откатов LLM: {rewriter.stats['fallback']}"
    if failed:
        msg += f"; ошибок: {len(failed)}"
    api.report(msg[:400], source="news", level="warn" if failed else "info", data=summary)
    _log("Готово.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.news", description="Конвейер новостей «Точка Звучит»")
    p.add_argument("--dry-run", action="store_true", help="только показать редакционный отбор, без API и озвучки")
    p.add_argument("--force", action="store_true", help="собрать капсулы из свежих материалов без проверки новых guid")
    p.add_argument("--cap", type=int, default=6, help="максимум капсул за запуск (по умолчанию 6)")
    p.add_argument("--mains", type=int, default=2, help="сколько главных тем (диалог двух ведущих) собрать (по умолчанию 2)")
    p.add_argument("--extended", type=int, default=0, help="устарело: расширенный монолог заменён диалогом главной темы")
    p.add_argument("--digests", type=int, default=2, help="сколько вариантов дайджеста собрать (по умолчанию 2)")
    p.add_argument("--no-llm", action="store_true", help="не вызывать LLM: детерминированный откат текстов (для отладки)")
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
