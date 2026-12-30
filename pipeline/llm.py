"""LLM-провайдеры для «Разбора»: GitHub Models, Gemini API, OpenRouter.

Провайдер выбирается переменной LLM_PROVIDER (по умолчанию github). Ключи читаются
только из окружения и никогда не выводятся в логи. Ответ модели не является
доверенным: его проверяет и валидирует pipeline/analysis.py.
"""

from __future__ import annotations

import json
import os
from typing import Any

from . import api, config


class LlmError(RuntimeError):
    pass


DEFAULT_MODELS = {
    "cloudflare": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    "github": "openai/gpt-4.1-mini",
    "gemini": "gemini-2.0-flash",
    "openrouter": "deepseek/deepseek-chat-v3-0324:free",
}

# Для коротких радийных текстов новостей Llama 3.3 70B fast склонна отвечать
# слишком коротко; Llama 4 Scout соблюдает объём, JSON и чередование реплик.
DEFAULT_NEWS_MODELS = {
    "cloudflare": "@cf/meta/llama-4-scout-17b-16e-instruct",
}

PROVIDER_ALIASES = {
    "workers_ai": "cloudflare",
    "workers-ai": "cloudflare",
    "workersai": "cloudflare",
    "cf": "cloudflare",
}


def provider_name() -> str:
    # GitHub Models полностью закрыт 30.07.2026, поэтому по умолчанию используется
    # бесплатный Workers AI (Cloudflare binding); Gemini/OpenRouter — заменой через env.
    value = (config.env("LLM_PROVIDER") or "cloudflare").strip().lower()
    value = PROVIDER_ALIASES.get(value, value)
    return value if value in DEFAULT_MODELS else "cloudflare"


def model_name(provider: str | None = None, purpose: str = "default") -> str:
    """Модель провайдера. purpose="news" — отдельная модель для переписывания новостей."""
    prov = provider or provider_name()
    if purpose == "news":
        explicit_news = config.env("NEWS_LLM_MODEL") or config.env("LLM_MODEL_NEWS")
        if explicit_news:
            return explicit_news
    common = config.env("LLM_MODEL") or config.env(f"LLM_MODEL_{prov.upper()}")
    if common:
        return common
    if purpose == "news" and prov in DEFAULT_NEWS_MODELS:
        return DEFAULT_NEWS_MODELS[prov]
    return DEFAULT_MODELS[prov]


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], *, timeout: float = 120.0, attempts: int = 2) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "Accept": "application/json", **headers}
    try:
        _, raw, _ = api.http_request(url, method="POST", data=body, headers=hdrs, timeout=timeout, attempts=attempts)
    except api.ApiError as exc:
        raise LlmError(f"{provider_name()}: {str(exc)[:260]}") from None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception:
        raise LlmError(f"{provider_name()}: ответ не JSON ({len(raw)} байт)") from None
    if not isinstance(parsed, dict):
        raise LlmError(f"{provider_name()}: неожиданный формат ответа")
    return parsed


def _cloudflare_completion(system: str, user: str, model: str | None = None) -> str:
    """Workers AI через Worker binding: бесплатно, без новых ключей (нужен PIPELINE_TOKEN)."""
    if not config.pipeline_token():
        raise LlmError("Workers AI: не задан PIPELINE_TOKEN для вызова /api/pipeline/llm")
    try:
        data = api.worker_llm(system, user, model or model_name("cloudflare"))
    except api.ApiError as exc:
        raise LlmError(f"cloudflare: {str(exc)[:260]}") from None
    content = data.get("content") if isinstance(data, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise LlmError("Workers AI: пустой ответ")
    return content


def _github_completion(system: str, user: str, model: str | None = None) -> str:
    token = config.env("GITHUB_TOKEN")
    if not token:
        raise LlmError("GitHub Models: не задан GITHUB_TOKEN (в Actions нужен permissions: models: read)")
    provider = "github"
    url = "https://models.github.ai/inference/chat/completions"
    payload = {
        "model": model or model_name(provider),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.35,
        "max_tokens": 1400,
    }
    data = _post_json(url, payload, {"Authorization": f"Bearer {token}"})
    try:
        content = data["choices"][0]["message"]["content"]
    except Exception:
        raise LlmError("GitHub Models: в ответе нет choices[0].message.content") from None
    if not isinstance(content, str) or not content.strip():
        raise LlmError("GitHub Models: пустой ответ модели")
    return content


def _gemini_completion(system: str, user: str, model: str | None = None) -> str:
    key = config.env("GEMINI_API_KEY")
    if not key:
        raise LlmError("Gemini: не задан GEMINI_API_KEY")
    provider = "gemini"
    model = model or model_name(provider)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": 0.35,
            "maxOutputTokens": 1600,
            "responseMimeType": "application/json",
        },
    }
    data = _post_json(url, payload, {"x-goog-api-key": key})
    try:
        parts = data["candidates"][0]["content"]["parts"]
        content = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    except Exception:
        raise LlmError("Gemini: в ответе нет текста кандидата") from None
    if not content.strip():
        raise LlmError("Gemini: пустой ответ модели")
    return content


def _openrouter_completion(system: str, user: str, model: str | None = None) -> str:
    key = config.env("OPENROUTER_API_KEY")
    if not key:
        raise LlmError("OpenRouter: не задан OPENROUTER_API_KEY")
    provider = "openrouter"
    url = "https://openrouter.ai/api/v1/chat/completions"
    payload = {
        "model": model or model_name(provider),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.35,
        "max_tokens": 1400,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "HTTP-Referer": "https://tochka-zvuchit.jam85.workers.dev",
        "X-Title": "Tochka Zvuchit",
    }
    data = _post_json(url, payload, headers)
    try:
        content = data["choices"][0]["message"]["content"]
    except Exception:
        raise LlmError("OpenRouter: в ответе нет choices[0].message.content") from None
    if not isinstance(content, str) or not content.strip():
        raise LlmError("OpenRouter: пустой ответ модели")
    return content


def complete(system: str, user: str, *, purpose: str = "default") -> str:
    """Возвращает сырой текстовый ответ выбранного провайдера."""
    provider = provider_name()
    model = model_name(provider, purpose)
    if provider == "cloudflare":
        return _cloudflare_completion(system, user, model)
    if provider == "gemini":
        return _gemini_completion(system, user, model)
    if provider == "openrouter":
        return _openrouter_completion(system, user, model)
    return _github_completion(system, user, model)


def completion_config(purpose: str = "default") -> dict[str, Any]:
    provider = provider_name()
    env_name = {
        "cloudflare": "PIPELINE_TOKEN",
        "github": "GITHUB_TOKEN",
        "gemini": "GEMINI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
    }[provider]
    key_present = bool(config.env(env_name))
    return {"provider": provider, "model": model_name(provider, purpose), "keyPresent": key_present}
