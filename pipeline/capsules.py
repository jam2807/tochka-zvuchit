"""Общие элементы капсул: концовка, обрезка текста и метаданные для Worker.

Радийные тексты новостей (диалог главной темы, дайджест одним ведущим) готовит
pipeline/newstext.py: LLM-переписывание с проверкой и детерминированный откат.
Единственная концовка — «Подробнее — на портале Точка.бай.».
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from .editorial import Article

PORTAL_OUTRO = "Подробнее — на портале Точка.бай."


def clip_text(text: str, limit: int) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) <= limit:
        return s
    cut = s.rfind(" ", 0, limit + 1)
    if cut < int(limit * 0.55):
        cut = limit
    return s[:cut].rstrip(" ,;:—–-") + "…"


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
