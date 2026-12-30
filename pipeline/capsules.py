"""Шаблонные тексты капсул и метаданные для Worker.

Только детерминированные шаблоны по заголовку и анонсу RSS: без LLM и без
переписывания смысла. Тексты сразу нормализуются для озвучки.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from .editorial import Article, usable_lead_sentences
from .textnorm import normalize_for_tts

PORTAL_OUTRO = "Подробнее — на портале Точка.бай."
DIGEST_OUTRO = "Подробности — на портале Точка.бай."

_MAIN_INTROS = (
    "Главная тема. Рубрика «{label}».",
    "В центре внимания — рубрика «{label}».",
    "Главная тема выпуска. Рубрика «{label}».",
)
_DIGEST_INTROS = (
    "Дайджест новостей. Коротко о главном.",
    "Новости Точки Звучит. Коротко о главном.",
    "Дайджест Точки Звучит. Главное сейчас.",
)


def _stable_pick(seed_text: str, options: tuple[str, ...]) -> str:
    h = hashlib.sha1(seed_text.encode("utf-8")).digest()
    return options[h[0] % len(options)]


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


def _label(article: Article) -> str:
    return article.rubric_label or "Новости"


def build_main_text(article: Article) -> str:
    """Текст главной темы (уже нормализованный для TTS)."""
    label = _label(article)
    intro = _stable_pick(article.guid, _MAIN_INTROS).format(label=label)
    parts = [intro, _sentence(clip_text(article.title, 240))]
    parts.extend(usable_lead_sentences(article, max_chars=780))
    parts.append(PORTAL_OUTRO)
    raw = " ".join(p for p in parts if p)
    return normalize_for_tts(raw)


def build_digest_text(items: list[Article]) -> str:
    """Текст дайджеста из до 4 материалов (уже нормализованный для TTS)."""
    if not items:
        return ""
    seed = "|".join(a.guid for a in items)
    parts = [_stable_pick(seed, _DIGEST_INTROS)]
    for art in items:
        snippet_parts = usable_lead_sentences(art, max_chars=155)
        snippet = snippet_parts[0] if snippet_parts else ""
        block = f"Рубрика «{_label(art)}». {_sentence(clip_text(art.title, 140))}"
        if snippet:
            block += " " + _sentence(snippet)
        parts.append(block)
    parts.append(DIGEST_OUTRO)
    raw = " ".join(p for p in parts if p)
    return normalize_for_tts(raw)


def make_capsule_id(kind: str, key: str, now_epoch: int) -> str:
    """Стабильный id капсулы: main_2612300100_ab12cd."""
    ts = datetime.fromtimestamp(int(now_epoch), tz=timezone.utc).strftime("%y%m%d%H%M")
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:6]
    slug = "main" if kind == "main" else "digest"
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
        "rubric": _label(article),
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
