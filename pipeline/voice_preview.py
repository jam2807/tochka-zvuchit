"""Голосовая лаборатория: синтез короткой пробы edge-tts по заявке из админки.

Запускается отдельным workflow `voice-preview.yml` (workflow_dispatch) с параметрами
в переменных окружения: PREVIEW_ID, MODE (single|dialogue), PAYLOAD (JSON с text или
turns), VOICE_A, VOICE_B, RATE, PITCH. Результат (M4A) отправляется в Worker
POST /api/pipeline/voice-preview и временно хранится в KV; админка забирает его
по GET /api/admin/voice-preview/:id.

Движок — только edge-tts (allow_fallback=False): проба показывает именно то, что
прозвучит в эфире, без подмены на Silero/Piper. Для работы достаточно edge-tts и ffmpeg.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any

from . import api, audio, config, speech

PREVIEW_ID_RE = re.compile(r"^pv_[a-z0-9]{8,24}$")
VALID_VOICES = set(speech.EDGE_VOICES)
MAX_TOTAL_CHARS = 600
MAX_TURN_CHARS = 300
MAX_TURNS = 6


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _log(message: str) -> None:
    print(f"[voice-preview] {message}", flush=True)


def _log_err(message: str) -> None:
    print(f"[voice-preview] {message}", file=sys.stderr, flush=True)


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _valid_voice(value: str, default: str) -> str:
    v = (value or "").strip()
    if not v:
        return default
    if v not in VALID_VOICES:
        raise ValueError(f"Недопустимый голос: {v[:60]}")
    return v


def _strict_adjust(raw: str, *, unit: str, default: str, label: str) -> str:
    value = (raw or "").strip().replace(" ", "")
    if not value:
        return default
    m = re.fullmatch(r"([+-]?\d{1,3})(%|Hz)?", value, flags=re.IGNORECASE)
    if not m:
        raise ValueError(f"{label}: недопустимое значение {raw[:20]!r}")
    suffix = m.group(2) or unit
    if suffix.lower() != unit.lower():
        raise ValueError(f"{label}: ожидается значение в {unit}")
    n = int(m.group(1))
    if abs(n) > 30:
        raise ValueError(f"{label}: допустимо от -30 до +30 {unit}")
    return f"{n:+d}{unit}"


def parse_request(env: dict[str, str]) -> dict[str, Any]:
    """Проверяет параметры пробы; бросает ValueError с понятной причиной."""
    pid = (env.get("PREVIEW_ID") or "").strip()
    if not PREVIEW_ID_RE.match(pid):
        raise ValueError("Некорректный идентификатор пробы")

    raw_mode = (env.get("MODE") or "single").strip().lower()
    if raw_mode in ("dialog", "dialogue"):
        mode = "dialogue"
    elif raw_mode == "single":
        mode = "single"
    else:
        raise ValueError("MODE должен быть single или dialogue")

    try:
        payload = json.loads(env.get("PAYLOAD") or "{}")
    except Exception:
        raise ValueError("PAYLOAD не является корректным JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("PAYLOAD должен быть JSON-объектом")

    voice_a = _valid_voice(env.get("VOICE_A") or "", speech.EDGE_DEFAULT_VOICE)
    voice_b = _valid_voice(env.get("VOICE_B") or "", speech.EDGE_DIALOGUE_VOICES["B"])
    rate = _strict_adjust(env.get("RATE") or "", unit="%", default=speech.EDGE_DEFAULT_RATE, label="RATE")
    pitch = _strict_adjust(env.get("PITCH") or "", unit="Hz", default=speech.EDGE_DEFAULT_PITCH, label="PITCH")

    if mode == "single":
        text = _clean_text(payload.get("text"))
        if len(text) < 5:
            raise ValueError("Текст пробы слишком короткий")
        if len(text) > MAX_TOTAL_CHARS:
            raise ValueError(f"Текст пробы длиннее {MAX_TOTAL_CHARS} знаков")
        return {
            "id": pid,
            "mode": mode,
            "text": text,
            "voice_a": voice_a,
            "voice_b": voice_b,
            "rate": rate,
            "pitch": pitch,
        }

    raw_turns = payload.get("turns")
    if not isinstance(raw_turns, list) or not (2 <= len(raw_turns) <= MAX_TURNS):
        raise ValueError(f"Для диалога нужно от 2 до {MAX_TURNS} реплик")
    turns: list[dict[str, str]] = []
    total = 0
    roles: set[str] = set()
    for idx, turn in enumerate(raw_turns, start=1):
        if not isinstance(turn, dict):
            raise ValueError(f"Реплика {idx} некорректна")
        role = str(turn.get("speaker") or ("A" if idx % 2 else "B")).strip().upper()[:1]
        if role not in ("A", "B"):
            raise ValueError(f"Реплика {idx}: speaker должен быть A или B")
        text = _clean_text(turn.get("text"))
        if len(text) < 3:
            raise ValueError(f"Реплика {idx} слишком короткая")
        if len(text) > MAX_TURN_CHARS:
            raise ValueError(f"Реплика {idx} длиннее {MAX_TURN_CHARS} знаков")
        total += len(text)
        if total > MAX_TOTAL_CHARS:
            raise ValueError(f"Суммарный текст пробы длиннее {MAX_TOTAL_CHARS} знаков")
        turns.append({"speaker": role, "text": text})
        roles.add(role)
    if roles != {"A", "B"}:
        raise ValueError("В диалоге должны быть реплики обоих ведущих A и B")
    return {
        "id": pid,
        "mode": mode,
        "turns": turns,
        "voice_a": voice_a,
        "voice_b": voice_b,
        "rate": rate,
        "pitch": pitch,
    }


def _report(pid: str, **payload: Any) -> bool:
    """Best-effort отправка результата в Worker; никогда не бросает исключение."""
    if not PREVIEW_ID_RE.match(pid or ""):
        return False
    try:
        if not config.pipeline_token():
            _log_err("PIPELINE_TOKEN не задан — результат пробы некуда отправить")
            return False
        data = {"id": pid, **payload}
        api.voice_preview_report(data)
        return True
    except Exception as exc:  # noqa: BLE001
        _log_err(f"Не удалось отправить результат пробы: {type(exc).__name__}: {str(exc)[:180]}")
        return False


def run(env: dict[str, str] | None = None) -> int:
    env = dict(os.environ if env is None else env)
    pid = (env.get("PREVIEW_ID") or "").strip()
    try:
        req = parse_request(env)
    except Exception as exc:
        _log_err(f"Некорректная заявка: {exc}")
        _report(pid, status="error", message=f"Некорректная заявка: {str(exc)[:240]}")
        return 2

    work_root = config.cache_dir() / "work"
    work_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{req['id']}_", dir=str(work_root)))
    try:
        voice_wav = work / "voice.wav"
        if req["mode"] == "single":
            _log(f"Синтез пробы {req['id']}: один голос {req['voice_a']}, {req['rate']} / {req['pitch']}")
            synth = speech.synthesize(
                req["text"],
                engine="edge",
                allow_fallback=False,
                edge_voice=req["voice_a"],
                edge_rate=req["rate"],
                edge_pitch=req["pitch"],
                out_path=voice_wav,
                work_dir=work,
                timeout=10.0,
                normalize=False,
            )
        else:
            _log(
                f"Синтез пробы {req['id']}: диалог {req['voice_a']} + {req['voice_b']}, "
                f"реплик {len(req['turns'])}, {req['rate']} / {req['pitch']}"
            )
            synth = speech.synthesize_dialogue(
                req["turns"],
                engine="edge",
                allow_fallback=False,
                edge_voices={"A": req["voice_a"], "B": req["voice_b"]},
                edge_rate=req["rate"],
                edge_pitch=req["pitch"],
                out_path=voice_wav,
                work_dir=work,
                timeout=10.0,
                normalize=False,
            )
        m4a = work / "preview.m4a"
        info = audio.build_preview_audio(voice_wav, m4a)
        raw = m4a.read_bytes()
        if len(raw) < 1200 or len(raw) > 2_500_000:
            raise RuntimeError(f"Размер пробы вне допустимых пределов ({len(raw)} байт)")
        payload = {
            "status": "done",
            "audioBase64": "data:audio/mp4;base64," + base64.b64encode(raw).decode("ascii"),
            "duration": round(float(info["duration"]), 3),
            "voice": synth["voice"],
            "engine": synth["engine"],
            "mode": req["mode"],
            "rate": req["rate"],
            "pitch": req["pitch"],
        }
        if not _report(req["id"], **payload):
            return 1
        _log(f"Готово: {synth['voice']}, {info['duration']:.1f} с, {len(raw)} байт")
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {str(exc)[:260]}"
        _log_err(f"Ошибка синтеза пробы {req['id']}: {msg}")
        traceback.print_exc(file=sys.stderr)
        _report(req["id"], status="error", message=msg)
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    _configure_stdio()
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
