"""Тексты капсул и метаданные для Worker.

Только детерминированные правила: заголовок + первое предложение лида (RSS или
полный лид со страницы статьи). Без вступлений, рубрик и LLM-пересказа.
Единственная концовка — «Подробнее — на портале Точка.бай.».
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from .editorial import Article, usable_lead_sentences
from .textnorm import normalize_for_tts

PORTAL_OUTRO = "Подробнее — на портале Точка.бай."


def _sentence(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if not s:
        return ""
    if s[-1] in ".!?…":
        return s
    if len(s) >= 2 and s[-1] in "»\"')" and s[-2] in ".!?…":
        return s
    s = s.rstrip(",;:—–- ")
    if not s:
        return ""
    return s + "."


def clip_text(text: str, limit: int) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) <= limit:
        return s
    cut = s.rfind(" ", 0, limit + 1)
    if cut < int(limit * 0.55):
        cut = limit
    return s[:cut].rstrip(" ,;:—–-") + "…"


def first_sentence(article: Article, limit: int = 230) -> str:
    """Первое законченное предложение лида (или аккуратно обрезанное первое)."""
    sents = article.sentences or usable_lead_sentences(article, max_chars=limit)
    if not sents:
        return ""
    return _sentence(clip_text(sents[0], limit))


def lead_sentences(article: Article, *, max_sentences: int = 3, max_chars: int = 430) -> list[str]:
    sents = usable_lead_sentences(article, max_chars=max_chars)
    out = []
    for s in sents[:max_sentences]:
        cleaned = _sentence(clip_text(s, max_chars))
        if cleaned:
            out.append(cleaned)
    return out


def build_main_text(article: Article, *, extended: bool = False) -> str:
    """Короткая тема: заголовок + первое предложение. Расширенная: + 2–3 предложения лида."""
    title = _sentence(clip_text(article.title, 220))
    if extended:
        sents = lead_sentences(article, max_sentences=3, max_chars=430)
    else:
        first = first_sentence(article, limit=240)
        sents = [first] if first else []
    parts = [title, *sents, PORTAL_OUTRO]
    raw = " ".join(p for p in parts if p)
    return normalize_for_tts(raw)


def build_extended_text(article: Article) -> str:
    """Расширенная главная тема. Пустая строка, если в лиде меньше двух предложений."""
    sents = lead_sentences(article, max_sentences=3, max_chars=430)
    if len(sents) < 2:
        return ""
    return build_main_text(article, extended=True)


def build_digest_text(items: list[Article]) -> str:
    """Дайджест: по каждому материалу заголовок + первое предложение, затем одна концовка."""
    if not items:
        return ""
    parts: list[str] = []
    for art in items:
        title = _sentence(clip_text(art.title, 150))
        first = first_sentence(art, limit=210)
        block = " ".join(p for p in (title, first) if p)
        if block:
            parts.append(block)
    if not parts:
        return ""
    parts.append(PORTAL_OUTRO)
    return normalize_for_tts(" ".join(parts))


def make_capsule_id(kind: str, key: str, now_epoch: int) -> str:
    """Стабильный id капсулы: main_2612300100_ab12cd."""
    ts = datetime.fromtimestamp(int(now_epoch), tz=timezone.utc).strftime("%y%m%d%H%M")
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:6]
    slug = "main" if kind == "main" else "digest" if kind == "digest" else "analysis"
    return f"{slug}_{ts}_{digest}"


def source_entry(article: Article) -> dict:
    return {
        "guid": article.guid,
        "title": clip_text(article.title, 300),
        "link": article.link,
    }


def main_capsule_meta(article: Article) -> dict:
    """Метаданные главной капсулы без аудио/текста."""
    return {
        "kind": "main",
        "title": clip_text(article.title, 230),
        "rubric": article.rubric_label or "Новости",
        "link": article.link,
        "publishedAt": int(article.published_at),
        "sources": [source_entry(article)],
    }


def digest_capsule_meta(items: list[Article]) -> dict:
    """Метаданные дайджеста без аудио/текста."""
    first = items[0]
    title = clip_text("Дайджест: " + first.title, 230)
    published = max(int(a.published_at) for a in items)
    return {
        "kind": "digest",
        "title": title,
        "rubric": "Дайджест",
        "link": first.link,
        "publishedAt": published,
        "sources": [source_entry(a) for a in items],
    }
