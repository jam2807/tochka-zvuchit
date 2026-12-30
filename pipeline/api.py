"""HTTP-клиент конвейера «Точка Звучит».

Только stdlib: urllib + certifi (если установлен). Токены читаются из окружения
и никогда не попадают в логи, сообщения об ошибках или данные отчётов.
"""

from __future__ import annotations

import json
import random
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from . import config


class ApiError(RuntimeError):
    """Ошибка API с безопасным для логов описанием."""

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


def _log(message: str) -> None:
    # Логи пишутся в stderr без заголовков авторизации.
    import sys

    print(f"[api] {message}", file=sys.stderr, flush=True)


def ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def http_request(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 45.0,
    attempts: int = 3,
    retry_statuses: tuple[int, ...] = (408, 425, 429, 500, 502, 503, 504),
) -> tuple[int, bytes, dict[str, str]]:
    """HTTP-запрос с повторами для временных сбоев.

    Возвращает (status, body, headers). Для не-2xx выбрасывает ApiError.
    """
    if not url.lower().startswith(("https://", "http://")):
        raise ApiError(f"Недопустимый URL: {url[:80]}")
    hdrs = {
        "User-Agent": config.USER_AGENT,
        "Accept": "*/*",
    }
    if headers:
        hdrs.update(headers)

    last_error: Exception | None = None
    attempts = max(1, int(attempts))
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as resp:
                body = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return int(resp.status), body, resp_headers
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            try:
                body = exc.read()
            except Exception:
                body = b""
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            resp_headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
            if status in retry_statuses and attempt + 1 < attempts:
                last_error = RuntimeError(f"HTTP {status}")
                delay = min(10.0, 1.2 * (2**attempt)) + random.uniform(0.0, 0.35)
                _log(f"HTTP {status} для {url.split('?')[0][:120]} — повтор через {delay:.1f} с")
                time.sleep(delay)
                continue
            message = _error_message_from_body(body, status)
            raise ApiError(message, status=status) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = RuntimeError(f"{type(exc).__name__}")
            if attempt + 1 < attempts:
                delay = min(10.0, 1.2 * (2**attempt)) + random.uniform(0.0, 0.35)
                _log(f"Сетевая ошибка ({type(exc).__name__}) для {url.split('?')[0][:120]} — повтор через {delay:.1f} с")
                time.sleep(delay)
                continue
            reason = getattr(exc, "reason", exc)
            raise ApiError(f"Сетевая ошибка при обращении к {url.split('?')[0][:120]}: {reason}") from None
    raise ApiError(f"Не удалось выполнить запрос: {last_error}")


def _error_message_from_body(body: bytes, status: int) -> str:
    text = body.decode("utf-8", errors="replace")[:4096]
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            code = str(parsed.get("error") or parsed.get("code") or "").strip()
            message = str(parsed.get("message") or "").strip()
            if message:
                return f"HTTP {status}: {message}" + (f" [{code}]" if code else "")
            if code:
                return f"HTTP {status}: {code}"
    except Exception:
        pass
    # HTML/текст ошибки может быть длинным — убираем теги и оставляем короткий фрагмент.
    plain = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    plain = re.sub(r"<[^>]+>", " ", plain)
    short = " ".join(plain.split())[:180]
    return f"HTTP {status}" + (f": {short}" if short else "")


def http_get_bytes(
    url: str,
    *,
    timeout: float = 45.0,
    attempts: int = 3,
    headers: dict[str, str] | None = None,
) -> bytes:
    _, body, _ = http_request(url, method="GET", headers=headers, timeout=timeout, attempts=attempts)
    return body


def _pipeline_token() -> str:
    token = config.pipeline_token()
    if not token:
        raise ApiError("Не задан PIPELINE_TOKEN — запрос к API невозможен")
    return token


def pipeline_call(
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 60.0,
    attempts: int = 3,
) -> dict[str, Any]:
    """POST на /api/pipeline/* с Bearer-токеном. Возвращает JSON-объект."""
    if not path.startswith("/"):
        path = "/" + path
    base = config.api_base_url().rstrip("/")
    url = base + path
    body = json.dumps(payload if payload is not None else {}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {_pipeline_token()}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }
    _, raw, _ = http_request(url, method="POST", data=body, headers=headers, timeout=timeout, attempts=attempts)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception:
        raise ApiError(f"API вернул не JSON ({(base + path)[:120]})") from None
    if not isinstance(parsed, dict):
        raise ApiError("API вернул неожиданный JSON")
    return parsed


# ---------------------------------------------------------------------------
# Pipeline API methods
# ---------------------------------------------------------------------------


def check(guids: list[str]) -> dict[str, Any]:
    """Проверяет, какие guid уже обработаны, и отдаёт недавние капсулы."""
    return pipeline_call("/api/pipeline/check", {"guids": list(guids)})


def ingest(capsules: list[dict[str, Any]]) -> dict[str, Any]:
    """Загружает капсулы (аудио base64 + метаданные) в Worker."""
    return pipeline_call("/api/pipeline/ingest", {"capsules": capsules}, timeout=150.0)


def worker_article(url: str) -> dict[str, Any]:
    """Загружает HTML статьи tochka.by через Worker (обход анти-бот проверки для IP дата-центров)."""
    return pipeline_call("/api/pipeline/article", {"url": str(url)}, timeout=70.0, attempts=2)


def worker_llm(system: str, user: str, model: str = "") -> dict[str, Any]:
    """LLM через Worker (Workers AI binding): используется при LLM_PROVIDER=cloudflare."""
    payload: dict[str, Any] = {"system": str(system), "user": str(user)}
    if model:
        payload["model"] = str(model)
    return pipeline_call("/api/pipeline/llm", payload, timeout=120.0, attempts=2)


def voice_preview_report(payload: dict[str, Any]) -> dict[str, Any]:
    """Отправляет результат голосовой пробы из workflow voice-preview.yml в Worker."""
    return pipeline_call("/api/pipeline/voice-preview", payload, timeout=60.0, attempts=2)


def music(manifest: dict[str, Any]) -> dict[str, Any]:
    """Публикует музыкальный манифест в Worker (после загрузки аудио в KV)."""
    return pipeline_call("/api/pipeline/music", {"manifest": manifest}, timeout=90.0)


def music_check() -> dict[str, Any]:
    """Возвращает список треков, аудио которых уже загружено в KV Worker."""
    return pipeline_call("/api/pipeline/music/check", {}, timeout=60.0)


def music_upload(id: str, file: str, duration: Any, audio_base64: str) -> dict[str, Any]:
    """Загружает аудио трека (base64 M4A) в KV Worker."""
    payload = {
        "id": str(id),
        "file": str(file),
        "duration": duration,
        "audioBase64": audio_base64,
    }
    return pipeline_call("/api/pipeline/music/upload", payload, timeout=180.0, attempts=2)


def rebuild(horizon_hours: int = 24) -> dict[str, Any]:
    """Пересобирает будущие сегменты расписания."""
    return pipeline_call("/api/pipeline/rebuild", {"horizonHours": int(horizon_hours)}, timeout=90.0)


def report(
    message: str,
    *,
    source: str = "pipeline",
    level: str = "info",
    data: dict[str, Any] | None = None,
) -> bool:
    """Best-effort запись события в журнал Worker. Никогда не бросает исключение."""
    try:
        if not config.pipeline_token():
            return False
        payload: dict[str, Any] = {"source": source, "level": level, "message": str(message)[:400]}
        if data is not None:
            payload["data"] = data
        pipeline_call("/api/pipeline/report", payload, timeout=30.0, attempts=2)
        return True
    except Exception as exc:
        _log(f"Не удалось отправить отчёт в Worker: {type(exc).__name__}: {str(exc)[:160]}")
        return False
