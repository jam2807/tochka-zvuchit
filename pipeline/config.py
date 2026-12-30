"""Конфигурация конвейера «Точка Звучит».

Все секреты читаются только из переменных окружения и никогда не печатаются.
Публичный адрес по умолчанию — https://tochka-zvuchit.jam85.workers.dev
(сайт и API обслуживает один Cloudflare Worker; pages.dev заблокирован в Беларуси).
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PUBLIC_DIR = REPO_ROOT / "public"
MUSIC_DIR = PUBLIC_DIR / "media" / "music"
FALLBACK_DIR = PUBLIC_DIR / "media" / "fallback"
MANIFEST_PATH = PUBLIC_DIR / "music" / "manifest.json"
ACESTEP_TEMPLATE_PATH = REPO_ROOT / "pipeline" / "acestep_payload.json"

STATION_NAME = "Точка Звучит"
STATION_TAGLINE = "Портал, который звучит"

DEFAULT_PUBLIC_URL = "https://tochka-zvuchit.jam85.workers.dev"
RSS_URL = os.environ.get("TZ_RSS_URL", "https://tochka.by/articles/rss/")
RSS_FALLBACK_URL = "https://tochka.by/articles/"
USER_AGENT = (
    "Mozilla/5.0 (compatible; TochkaZvuchitPipeline/1.0; +https://tochka-zvuchit.jam85.workers.dev)"
)

MINSK_TZ = timezone(timedelta(hours=3))

# Mirrors worker/src/time.js.
DAYPART_ORDER = ["morning", "day", "evening", "attention", "night"]
DAYPARTS = {
    "morning": {"title": "Утро на Точке Звучит", "short": "Утро", "bpm": (110, 122)},
    "day": {"title": "День на Точке Звучит", "short": "День", "bpm": (95, 115)},
    "evening": {"title": "Вечерний драйв", "short": "Вечер", "bpm": (115, 125)},
    "attention": {"title": "Точка внимания", "short": "Точка внимания", "bpm": (82, 104)},
    "night": {"title": "Ночная волна", "short": "Ночь", "bpm": (68, 98)},
}

# Editorial limits.
MAX_ARTICLE_AGE_SEC = 36 * 3600
DIGEST_SIZE = 4


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def api_base_url() -> str:
    """Базовый URL Worker: TZ_API_BASE, затем WORKER_URL, затем публичный адрес по умолчанию."""
    for name in ("TZ_API_BASE", "WORKER_URL"):
        value = env(name)
        if value:
            return value.rstrip("/")
    return DEFAULT_PUBLIC_URL


def public_base_url() -> str:
    """Публичный адрес сайта и API (Worker со статикой)."""
    return (env("TZ_ASSETS_BASE") or DEFAULT_PUBLIC_URL).rstrip("/")


# Обратная совместимость с прежним именем.
assets_base_url = public_base_url


def pipeline_token() -> str:
    return env("PIPELINE_TOKEN")


def cache_dir() -> Path:
    path = Path(env("TZ_CACHE_DIR") or (REPO_ROOT / ".pipeline-cache"))
    return path


def voices_dir() -> Path:
    override = env("TZ_VOICES_DIR")
    return Path(override) if override else cache_dir() / "voices"


def piper_bin_override() -> str:
    return env("PIPER_BIN")


def ffmpeg_bin() -> str:
    return env("FFMPEG_BIN", "ffmpeg")


def ffprobe_bin() -> str:
    return env("FFPROBE_BIN", "ffprobe")


def now_epoch() -> int:
    return int(datetime.now(tz=timezone.utc).timestamp())


def daypart_for_epoch(epoch: int) -> str:
    """Часть суток по минскому времени (UTC+3 круглый год) — как в Worker."""
    hour = (int(epoch) + 3 * 3600) // 3600 % 24
    if 7 <= hour < 10:
        return "morning"
    if 10 <= hour < 17:
        return "day"
    if 17 <= hour < 20:
        return "evening"
    if 20 <= hour < 23:
        return "attention"
    return "night"


def minsk_now(epoch: int | None = None) -> datetime:
    ts = now_epoch() if epoch is None else int(epoch)
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(MINSK_TZ)
