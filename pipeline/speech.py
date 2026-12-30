"""Озвучка текста: edge-tts (нейроголоса) → Silero v5_ru → Piper.

Основной движок — edge-tts (неофициальный бесплатный доступ к голосам Microsoft,
без ключей). При сбое сети/сервиса автоматически включается локальный Silero
v5_ru, затем Piper. Piper скачивается официальным релизом (пакеты Python piper
на Windows падают), голоса — из rhasspy/piper-voices с очисткой конфига.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import wave
import zipfile
from pathlib import Path
from typing import Any

from . import api, config
from .textnorm import normalize_for_tts, split_tts_lines

PRIMARY_VOICE = "dmitri"
FALLBACK_VOICE = "denis"
VALID_VOICES = ("dmitri", "denis")

# edge-tts — основной движок. Голоса: A — низкий мягкий мужской (Dmitry),
# B — мягкий женский мультиязычный (Ava); резервные — Svetlana и Andrew.
EDGE_VOICES = (
    "ru-RU-DmitryNeural",
    "en-US-AvaMultilingualNeural",
    "ru-RU-SvetlanaNeural",
    "en-US-AndrewMultilingualNeural",
)
EDGE_DEFAULT_VOICE = "ru-RU-DmitryNeural"
EDGE_FALLBACK_VOICE = "ru-RU-SvetlanaNeural"
EDGE_DIALOGUE_VOICES = {"A": "ru-RU-DmitryNeural", "B": "en-US-AvaMultilingualNeural"}
EDGE_DIALOGUE_FALLBACKS = {"A": "en-US-AndrewMultilingualNeural", "B": "ru-RU-SvetlanaNeural"}
EDGE_FALLBACK_VOICE_NAMES = {
    "ru-RU-DmitryNeural": "en-US-AndrewMultilingualNeural",
    "en-US-AvaMultilingualNeural": "ru-RU-SvetlanaNeural",
    "ru-RU-SvetlanaNeural": "en-US-AvaMultilingualNeural",
    "en-US-AndrewMultilingualNeural": "ru-RU-DmitryNeural",
}
EDGE_DEFAULT_RATE = "-4%"
EDGE_DEFAULT_PITCH = "-3Hz"
EDGE_DEFAULT_VOLUME = "+0%"
EDGE_ATTEMPTS = 3
EDGE_ATTEMPT_TIMEOUT = 12.0
EDGE_RETRY_DELAY = 1.0

# Silero TTS v5_ru (CC BY-NC 4.0) — первый резервный движок; Piper — технический fallback.
SILERO_SPEAKERS = ("aidar", "baya", "kseniya", "xenia", "eugene")
SILERO_DEFAULT_VOICE = "baya"
SILERO_DIALOGUE_VOICES = {"A": "aidar", "B": "baya"}
PIPER_DIALOGUE_VOICES = {"A": "dmitri", "B": "denis"}
_SILERO_MODEL_CACHE: dict[str, Any] = {}

PIPER_RELEASE = "2023.11.14-2"
PIPER_LINUX_URL = (
    f"https://github.com/rhasspy/piper/releases/download/{PIPER_RELEASE}/piper_linux_x86_64.tar.gz"
)
PIPER_WINDOWS_URL = (
    f"https://github.com/rhasspy/piper/releases/download/{PIPER_RELEASE}/piper_windows_amd64.zip"
)
VOICE_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU"


class SpeechError(RuntimeError):
    pass


def _log(message: str) -> None:
    print(f"[speech] {message}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Piper binary provisioning
# ---------------------------------------------------------------------------


def _find_espeak_data(exe_dir: Path) -> Path | None:
    candidates = [
        exe_dir / "espeak-ng-data",
        exe_dir.parent / "espeak-ng-data",
        exe_dir / "piper" / "espeak-ng-data",
    ]
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def _find_binary(root: Path, names: tuple[str, ...]) -> Path | None:
    for name in names:
        direct = root / name
        if direct.is_file():
            return direct
    for p in root.rglob("*"):
        if p.is_file() and p.name in names:
            return p
    return None


def _download_file(url: str, dest: Path, *, min_size: int = 1024, timeout: float = 300.0) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    if part.exists():
        try:
            part.unlink()
        except OSError:
            pass
    data = api.http_get_bytes(url, timeout=timeout, attempts=3)
    if len(data) < min_size:
        raise SpeechError(f"Скачанный файл слишком мал ({len(data)} байт): {url[:120]}")
    part.write_bytes(data)
    os.replace(part, dest)


def _safe_extract_tar(archive: Path, dest: Path) -> None:
    """Распаковка tar.gz с проверкой путей и ссылок.

    В официальном Linux-архиве Piper есть относительные симлинки библиотек
    (libpiper_phonemize.so -> libpiper_phonemize.so.1 -> ...). Их нужно
    сохранить, но запретить абсолютные ссылки, выход за пределы каталога и
    специальные файлы.
    """
    dest_resolved = dest.resolve()

    def _inside(path_str: str) -> bool:
        p = Path(os.path.normpath(path_str))
        try:
            p.relative_to(dest_resolved)
            return p != dest_resolved
        except ValueError:
            return False

    with tarfile.open(archive, "r:gz") as tf:
        all_members = tf.getmembers()
        for member in all_members:
            target = os.path.normpath(os.path.join(str(dest_resolved), member.name))
            if not _inside(target):
                raise SpeechError("Архив Piper содержит подозрительный путь")
            if member.ischr() or member.isblk() or member.isfifo() or member.isdev():
                raise SpeechError("Архив Piper содержит специальный файл — распаковка отменена")
            if member.issym():
                link = member.linkname or ""
                if not link or os.path.isabs(link):
                    raise SpeechError("Архив Piper содержит абсолютную ссылку — распаковка отменена")
                link_target = os.path.normpath(os.path.join(os.path.dirname(target), link))
                if not _inside(link_target):
                    raise SpeechError("Архив Piper содержит ссылку за пределы каталога — распаковка отменена")
            elif member.islnk():
                link = member.linkname or ""
                link_target = os.path.normpath(os.path.join(str(dest_resolved), link))
                if not link or os.path.isabs(link) or not _inside(link_target):
                    raise SpeechError("Архив Piper содержит жёсткую ссылку за пределы каталога")
        try:
            tf.extractall(dest, members=all_members, filter="tar")
        except TypeError:
            # Python < 3.12 не знает параметр filter; проверки уже выполнены выше.
            tf.extractall(dest, members=all_members)


def _safe_extract_zip(archive: Path, dest: Path) -> None:
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep) and target != dest_resolved:
                raise SpeechError("Архив Piper содержит подозрительный путь")
        zf.extractall(dest)


def ensure_piper(override: str | None = None) -> tuple[Path, Path | None]:
    """Возвращает (путь к piper, путь к espeak-ng-data или None)."""
    override = (override if override is not None else config.piper_bin_override()).strip()
    if override:
        exe = Path(override)
        if not exe.is_file():
            found = shutil.which(override)
            if not found:
                raise SpeechError(f"PIPER_BIN не найден: {override}")
            exe = Path(found)
        exe = exe.resolve()
        return exe, _find_espeak_data(exe.parent)

    cache = config.cache_dir()
    is_win = os.name == "nt"
    root = cache / ("piper-win" if is_win else "piper-linux")
    names = ("piper.exe",) if is_win else ("piper",)
    existing = _find_binary(root, names) if root.is_dir() else None
    if existing:
        return existing, _find_espeak_data(existing.parent)

    url = PIPER_WINDOWS_URL if is_win else PIPER_LINUX_URL
    _log(f"Скачиваю Piper {PIPER_RELEASE} для {os.name}…")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tzpiper_", dir=str(cache)) as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / ("piper.zip" if is_win else "piper.tar.gz")
        _download_file(url, archive, min_size=1_000_000, timeout=300.0)
        extract_dir = tmp_path / "extract"
        extract_dir.mkdir()
        if is_win:
            _safe_extract_zip(archive, extract_dir)
        else:
            _safe_extract_tar(archive, extract_dir)
        exe = _find_binary(extract_dir, names)
        if not exe:
            raise SpeechError("В архиве Piper не найден исполняемый файл")
        # Переносим содержимое каталога с бинарником в постоянный кэш.
        src_root = exe.parent
        for item in src_root.iterdir():
            target = root / item.name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    target.unlink(missing_ok=True)
            shutil.move(str(item), str(target))
    final_exe = _find_binary(root, names)
    if not final_exe:
        raise SpeechError("Не удалось установить Piper в кэш")
    if not is_win:
        try:
            final_exe.chmod(final_exe.stat().st_mode | 0o111)
        except OSError:
            pass
    return final_exe, _find_espeak_data(final_exe.parent)


# ---------------------------------------------------------------------------
# Voices
# ---------------------------------------------------------------------------


def _voice_urls(voice: str) -> tuple[str, str]:
    base = f"{VOICE_BASE_URL}/{voice}/medium/ru_RU-{voice}-medium"
    return base + ".onnx", base + ".onnx.json"


def _sanitize_voice_config(raw_path: Path, out_path: Path) -> None:
    """Убирает из phoneme_id_map ключи длиннее одного символа (aɪ, aʊ, …)."""
    try:
        data = json.loads(raw_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SpeechError(f"Некорректный JSON конфига голоса {raw_path.name}: {exc}") from None
    pm = data.get("phoneme_id_map")
    changed = False
    if isinstance(pm, dict):
        filtered = {k: v for k, v in pm.items() if isinstance(k, str) and len(k) == 1}
        if len(filtered) != len(pm):
            changed = True
        data["phoneme_id_map"] = filtered
    # Всегда пишем заново, чтобы файл был валидным и без старых поломок.
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, out_path)
    if changed:
        _log(f"Конфиг голоса {raw_path.name} очищен от многокодовых фонем")


def ensure_voice(voice: str = PRIMARY_VOICE, *, voices_dir: str | os.PathLike[str] | None = None) -> tuple[Path, Path]:
    """Гарантирует наличие модели и очищенного конфига. Возвращает (model, config)."""
    if voice not in VALID_VOICES:
        raise SpeechError(f"Неизвестный голос: {voice}")
    vdir = Path(voices_dir) if voices_dir is not None else config.voices_dir()
    vdir.mkdir(parents=True, exist_ok=True)
    model_name = f"ru_RU-{voice}-medium.onnx"
    raw_cfg_name = model_name + ".json"
    model_path = vdir / model_name
    raw_cfg = vdir / raw_cfg_name
    clean_cfg = vdir / f"ru_RU-{voice}-medium.tz.json"

    model_url, cfg_url = _voice_urls(voice)
    if not (model_path.is_file() and model_path.stat().st_size > 1_000_000):
        _log(f"Скачиваю голос {voice} (модель ~63 МБ)…")
        _download_file(model_url, model_path, min_size=1_000_000, timeout=600.0)
    if not (raw_cfg.is_file() and raw_cfg.stat().st_size > 500):
        _log(f"Скачиваю конфиг голоса {voice}…")
        _download_file(cfg_url, raw_cfg, min_size=500, timeout=120.0)
    _sanitize_voice_config(raw_cfg, clean_cfg)
    return model_path, clean_cfg


# ---------------------------------------------------------------------------
# Synthesis
# ---------------------------------------------------------------------------


def _run_piper_line(
    exe: Path,
    espeak_data: Path | None,
    model: Path,
    cfg: Path,
    text: str,
    out_wav: Path,
    *,
    length_scale: float,
    timeout: float,
) -> None:
    cmd = [
        str(exe),
        "-m",
        str(model),
        "-c",
        str(cfg),
        "-f",
        str(out_wav),
        "-q",
        "--length_scale",
        f"{length_scale:.3f}",
    ]
    if espeak_data is not None:
        cmd += ["--espeak_data", str(espeak_data)]
    try:
        proc = subprocess.run(
            cmd,
            input=(text + "\n").encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(exe.parent),
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise SpeechError(f"Piper не ответил за {timeout:.0f} с") from None
    except OSError as exc:
        raise SpeechError(f"Не удалось запустить Piper: {exc}") from None
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace")
        tail = " | ".join(line.strip() for line in err.strip().splitlines()[-3:])
        raise SpeechError(f"Piper завершился с кодом {proc.returncode}: {tail[:300]}")
    if not out_wav.is_file() or out_wav.stat().st_size < 200:
        raise SpeechError("Piper не создал WAV-файл")


def _concat_wavs(parts: list[Path], out_path: Path, *, gap_sec: float = 0.16, lead_sec: float = 0.12, tail_sec: float = 0.42) -> float:
    params: tuple[int, int, int, int, str, str] | None = None
    chunks: list[bytes] = []
    for idx, part in enumerate(parts):
        with wave.open(str(part), "rb") as wf:
            p = wf.getparams()
            base = (p.nchannels, p.sampwidth, p.framerate)
            if params is None:
                params = (p.nchannels, p.sampwidth, p.framerate, 0, p.comptype, p.compname)
            elif (params[0], params[1], params[2]) != base:
                raise SpeechError("Несовместимые параметры WAV от Piper")
            frames = wf.readframes(p.nframes)
        if not frames:
            continue
        if idx > 0:
            silence_bytes = int(params[2] * gap_sec) * params[0] * params[1]
            chunks.append(b"\x00" * silence_bytes)
        chunks.append(frames)
    if params is None or not chunks:
        raise SpeechError("Piper вернул пустое аудио")
    nch, sw, rate, _, comp, compname = params
    lead = b"\x00" * (int(rate * lead_sec) * nch * sw)
    tail = b"\x00" * (int(rate * tail_sec) * nch * sw)
    data = lead + b"".join(chunks) + tail
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as out:
        out.setnchannels(nch)
        out.setsampwidth(sw)
        out.setframerate(rate)
        out.setcomptype(comp, compname)
        out.writeframes(data)
    duration = len(data) / float(rate * nch * sw)
    return duration


# ---------------------------------------------------------------------------
# Silero TTS v5_ru (основной движок)
# ---------------------------------------------------------------------------


def default_engine() -> str:
    # «auto» = edge-tts → Silero → Piper. Можно закрепить движок через TZ_TTS_ENGINE.
    return (config.env("TZ_TTS_ENGINE", "auto") or "auto").strip().lower()


# ---------------------------------------------------------------------------
# edge-tts (основной движок)
# ---------------------------------------------------------------------------


def _allowed_edge_voice(value: str | None) -> str | None:
    v = (value or "").strip()
    return v if v in EDGE_VOICES else None


def _normalize_edge_adjust(value: Any, *, unit: str, default: str) -> str:
    """Приводит темп/тон к формату edge-tts: «-4%», «+0%», «-3Hz»."""
    s = str(value if value is not None else "").strip().replace(" ", "")
    if not s:
        return default
    m = re.fullmatch(r"([+-]?\d{1,3})(%|Hz)?", s, flags=re.IGNORECASE)
    if not m:
        return default
    suffix = m.group(2) or unit
    if suffix.lower() != unit.lower():
        return default
    n = int(m.group(1))
    if abs(n) > 50:
        return default
    return f"{n:+d}{unit}"


def _edge_rate(override: Any = None) -> str:
    value = override if override is not None else config.env("TZ_EDGE_RATE")
    return _normalize_edge_adjust(value, unit="%", default=EDGE_DEFAULT_RATE)


def _edge_pitch(override: Any = None) -> str:
    value = override if override is not None else config.env("TZ_EDGE_PITCH")
    return _normalize_edge_adjust(value, unit="Hz", default=EDGE_DEFAULT_PITCH)


def _edge_volume(override: Any = None) -> str:
    value = override if override is not None else config.env("TZ_EDGE_VOLUME")
    return _normalize_edge_adjust(value, unit="%", default=EDGE_DEFAULT_VOLUME)


def _resolve_edge_voice(explicit: str | None = None, *, role: str | None = None) -> str:
    if role:
        role = role.upper()
        env_key = "TZ_EDGE_VOICE_A" if role == "A" else "TZ_EDGE_VOICE_B"
        return (
            _allowed_edge_voice(explicit)
            or _allowed_edge_voice(config.env(env_key))
            or EDGE_DIALOGUE_VOICES.get(role, EDGE_DEFAULT_VOICE)
        )
    return (
        _allowed_edge_voice(explicit)
        or _allowed_edge_voice(config.env("TZ_EDGE_VOICE"))
        or EDGE_DEFAULT_VOICE
    )


def _edge_candidates(primary: str, *, role: str | None = None) -> list[str]:
    """Порядок голосов для повторов: основной → штатный голос роли → резерв → остальные.

    Штатные голоса (Dmitry для A/монолога, Ava для B) сейчас наиболее стабильны,
    поэтому при сбое экзотического выбора в лаборатории аудио всё равно получится.
    """
    if role:
        role = role.upper()
        stable = EDGE_DIALOGUE_VOICES.get(role, EDGE_DEFAULT_VOICE)
        env_key = "TZ_EDGE_FALLBACK_VOICE_A" if role == "A" else "TZ_EDGE_FALLBACK_VOICE_B"
        configured = _allowed_edge_voice(config.env(env_key)) or EDGE_DIALOGUE_FALLBACKS.get(role, EDGE_FALLBACK_VOICE)
    else:
        stable = EDGE_DEFAULT_VOICE
        configured = (
            _allowed_edge_voice(config.env("TZ_EDGE_VOICE_FALLBACK"))
            or EDGE_FALLBACK_VOICE_NAMES.get(primary)
            or EDGE_FALLBACK_VOICE
        )
    cands: list[str] = []
    for voice in (primary, stable, configured, *EDGE_VOICES):
        if voice and voice in EDGE_VOICES and voice not in cands:
            cands.append(voice)
    # Не больше трёх голосов: основной (с повторами) и два резервных по одной попытке.
    return cands[:3]


def _edge_attempts() -> int:
    raw = config.env("TZ_EDGE_ATTEMPTS")
    try:
        n = int(raw) if raw else EDGE_ATTEMPTS
    except ValueError:
        n = EDGE_ATTEMPTS
    return max(1, min(5, n))


def _edge_attempt_timeout(timeout: float) -> float:
    raw = config.env("TZ_EDGE_TIMEOUT")
    try:
        cap = float(raw) if raw else EDGE_ATTEMPT_TIMEOUT
    except ValueError:
        cap = EDGE_ATTEMPT_TIMEOUT
    cap = max(3.0, min(120.0, cap))
    return max(3.0, min(float(timeout or cap), cap))


def _synth_edge_audio(
    text: str,
    *,
    voice: str,
    out_mp3: Path,
    rate: str,
    pitch: str,
    volume: str,
    timeout: float,
) -> None:
    """Один вызов edge-tts: сохраняет MP3 (24 кГц, 48 кбит/с моно)."""
    try:
        import edge_tts  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise SpeechError(f"edge-tts не установлен: {type(exc).__name__}") from None

    async def _run() -> None:
        communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume)
        await asyncio.wait_for(communicate.save(str(out_mp3)), timeout=timeout)

    try:
        asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001
        raise SpeechError(f"{type(exc).__name__}: {str(exc)[:170]}") from None
    if not out_mp3.is_file() or out_mp3.stat().st_size < 600:
        raise SpeechError("сервис вернул пустое аудио")


def _mp3_to_wav(src: Path, dst: Path, *, timeout: float = 120.0) -> None:
    cmd = [
        config.ffmpeg_bin(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-vn",
        "-ar",
        "48000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(dst),
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except FileNotFoundError:
        raise SpeechError("Не найден ffmpeg для обработки аудио edge-tts") from None
    except subprocess.TimeoutExpired:
        raise SpeechError("ffmpeg не успел обработать аудио edge-tts") from None
    if proc.returncode != 0 or not dst.is_file() or dst.stat().st_size < 1000:
        err = proc.stderr.decode("utf-8", errors="replace")
        tail = " | ".join(line.strip() for line in err.strip().splitlines()[-2:])
        raise SpeechError(f"ffmpeg не преобразовал MP3 edge-tts: {tail[:220]}")


_EDGE_ABBREV_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"км²", re.IGNORECASE), "квадратных километров"),
    (re.compile(r"(?<![а-яa-z])м²|(?<![а-яa-z])м2(?![а-яa-z0-9])", re.IGNORECASE), "квадратных метров"),
    (re.compile(r"(?<![а-яa-z])(\d[\d,.]*)\s*га(?![а-яa-z])", re.IGNORECASE), r"\1 гектаров"),
    (re.compile(r"(?<![а-яa-z])л\.?\s*с\.?", re.IGNORECASE), "лошадиных сил"),
    (re.compile(r"(?<![а-яa-z])тыс\.?(?![а-яa-z])", re.IGNORECASE), "тысяч"),
    (re.compile(r"(?<![а-яa-z])млн\.?(?![а-яa-z])", re.IGNORECASE), "миллионов"),
    (re.compile(r"(?<![а-яa-z])млрд\.?(?![а-яa-z])", re.IGNORECASE), "миллиардов"),
    (re.compile(r"(?<![а-яa-z])руб\.?(?![а-яa-z])", re.IGNORECASE), "рублей"),
    (re.compile(r"€"), "евро"),
    (re.compile(r"₽"), "рублей"),
    (re.compile(r"\$"), "долларов"),
    (re.compile(r"°\s*C(?![а-яa-z])", re.IGNORECASE), "градусов Цельсия"),
    (re.compile(r"№\s*"), "номер "),
    (re.compile(r"(?<![а-яa-z])и\s+т\.\s*д\.(?![а-яa-z])", re.IGNORECASE), "и так далее"),
    (re.compile(r"(?<![а-яa-z])и\s+т\.\s*п\.(?![а-яa-z])", re.IGNORECASE), "и тому подобное"),
    (re.compile(r"(?<![а-яa-z])т\.\s*е\.(?![а-яa-z])", re.IGNORECASE), "то есть"),
    (re.compile(r"&"), " и "),
)


def prepare_for_edge(text: str) -> str:
    """Лёгкая подготовка текста для edge-tts: числа остаются цифрами, сокращения раскрываются.

    Нужна, чтобы «м²», «л.с.», «тыс.», «€» и т.п. не читались по буквам; числа,
    даты и проценты edge-tts произносит сам и правильно.
    """
    s = re.sub(r"\s+", " ", (text or "")).strip()
    if not s:
        return ""
    s = s.replace("–", " — ").replace("‑", "-")
    s = re.sub(r"\s+—\s+", " — ", s)
    for pat, repl in _EDGE_ABBREV_RULES:
        s = pat.sub(repl, s)
    s = re.sub(r"\s+([,.;:!?…])", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _synth_edge_turn(
    text: str,
    *,
    role: str | None,
    explicit_voice: str | None,
    out_wav: Path,
    work_dir: Path,
    index: int,
    rate: str,
    pitch: str,
    volume: str,
    timeout: float,
) -> tuple[str, bool]:
    """Озвучивает одну реплику edge-tts с повторами и резервным голосом.

    Возвращает (использованный голос, был ли использован резервный голос).
    """
    text = prepare_for_edge(text)
    primary = _resolve_edge_voice(explicit_voice, role=role)
    candidates = _edge_candidates(primary, role=role)
    attempts_primary = _edge_attempts()
    per_attempt_timeout = _edge_attempt_timeout(timeout)
    errors: list[str] = []
    for ci, voice in enumerate(candidates):
        attempts = attempts_primary if ci == 0 else 1
        for attempt in range(1, attempts + 1):
            mp3 = work_dir / f"edge_{index:03d}_{ci}_{attempt}.mp3"
            try:
                _synth_edge_audio(
                    text,
                    voice=voice,
                    out_mp3=mp3,
                    rate=rate,
                    pitch=pitch,
                    volume=volume,
                    timeout=per_attempt_timeout,
                )
                _mp3_to_wav(mp3, out_wav, timeout=min(60.0, max(15.0, per_attempt_timeout * 2)))
                return voice, ci > 0
            except Exception as exc:  # noqa: BLE001 — пробуем ещё раз / резервный голос
                errors.append(f"{voice}: {exc}")
                _log(f"edge-tts {voice}, попытка {attempt}/{attempts}: {str(exc)[:180]}")
                try:
                    mp3.unlink(missing_ok=True)
                except OSError:
                    pass
                if attempt < attempts:
                    time.sleep(EDGE_RETRY_DELAY * (2 ** (attempt - 1)))
        if ci == 0 and len(candidates) > 1:
            _log(f"edge-tts: голос {voice} не ответил, пробую резервный {candidates[1]}")
    raise SpeechError("edge-tts не озвучил текст: " + "; ".join(errors[-4:]))


def _synth_with_edge(
    *,
    text: str,
    work_dir: Path,
    out_path: Path,
    edge_voice: str | None,
    rate: str,
    pitch: str,
    volume: str,
    timeout: float,
) -> tuple[float, str, bool]:
    part = work_dir / "edge_single.wav"
    used_voice, fallback_voice = _synth_edge_turn(
        text,
        role=None,
        explicit_voice=edge_voice,
        out_wav=part,
        work_dir=work_dir,
        index=0,
        rate=rate,
        pitch=pitch,
        volume=volume,
        timeout=timeout,
    )
    duration = _concat_wavs([part], out_path, gap_sec=0.0, lead_sec=0.08, tail_sec=0.32)
    return duration, used_voice, fallback_voice


def _synth_with_edge_dialogue(
    *,
    clean: list[tuple[str, str]],
    roles: list[str],
    explicit_voices: dict[str, str] | None,
    work_dir: Path,
    out_path: Path,
    rate: str,
    pitch: str,
    volume: str,
    timeout: float,
) -> tuple[float, dict[str, str], bool]:
    parts: list[Path] = []
    used_map: dict[str, str] = {}
    fallback_any = False
    for i, (role, text) in enumerate(clean):
        part = work_dir / f"edge_turn_{i:03d}.wav"
        voice, used_fallback = _synth_edge_turn(
            text,
            role=role,
            explicit_voice=(explicit_voices or {}).get(role),
            out_wav=part,
            work_dir=work_dir,
            index=i,
            rate=rate,
            pitch=pitch,
            volume=volume,
            timeout=timeout,
        )
        parts.append(part)
        used_map[role] = voice
        fallback_any = fallback_any or used_fallback
    duration = _concat_wavs(parts, out_path, gap_sec=0.40, lead_sec=0.08, tail_sec=0.32)
    return duration, used_map, fallback_any


# ---------------------------------------------------------------------------
# Silero TTS v5_ru (первый резервный движок)
# ---------------------------------------------------------------------------


def _resolve_silero_voice(voice: str | None = None, *, role: str | None = None) -> str:
    if role and role.upper() in ("A", "B"):
        env_key = "TZ_SILERO_VOICE_A" if role.upper() == "A" else "TZ_SILERO_VOICE_B"
        candidate = config.env(env_key) or SILERO_DIALOGUE_VOICES[role.upper()]
    elif voice and voice in SILERO_SPEAKERS:
        candidate = voice
    else:
        candidate = config.env("TZ_SILERO_VOICE") or SILERO_DEFAULT_VOICE
    return candidate if candidate in SILERO_SPEAKERS else SILERO_DEFAULT_VOICE


SILERO_MODEL_URL = "https://models.silero.ai/models/tts/ru/v5_ru.pt"


def _load_silero_model():
    """Лениво загружает Silero v5_ru из кэша .pipeline-cache (без пакета silero)."""
    if "model" in _SILERO_MODEL_CACHE:
        return _SILERO_MODEL_CACHE["model"]
    try:
        import torch  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise SpeechError(f"Silero недоступен (нет torch): {type(exc).__name__}: {str(exc)[:160]}") from None
    try:
        try:
            threads = max(1, min(4, os.cpu_count() or 2))
            torch.set_num_threads(threads)
        except Exception:
            pass
        model_dir = config.cache_dir() / "silero"
        model_dir.mkdir(parents=True, exist_ok=True)
        model_path = model_dir / "v5_ru.pt"
        if not model_path.is_file() or model_path.stat().st_size < 1_000_000:
            _log("Скачиваю модель Silero v5_ru (~100 МБ)…")
            torch.hub.download_url_to_file(SILERO_MODEL_URL, str(model_path), progress=False)
        imp = torch.package.PackageImporter(str(model_path))
        model = imp.load_pickle("tts_models", "model")
        _SILERO_MODEL_CACHE["model"] = model
        return model
    except Exception as exc:  # noqa: BLE001
        raise SpeechError(f"Не удалось загрузить Silero v5_ru: {type(exc).__name__}: {str(exc)[:160]}") from None


def _write_silero_wav(audio: Any, sample_rate: int, out_wav: Path) -> None:
    try:
        import numpy as np  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise SpeechError(f"Для Silero нужен numpy: {exc}") from None
    if hasattr(audio, "detach"):
        audio = audio.detach().cpu().numpy()
    arr = np.asarray(audio, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        raise SpeechError("Silero вернул пустое аудио")
    arr = np.clip(arr, -1.0, 1.0)
    pcm = (arr * 32767.0).astype("<i2")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())


def _synth_with_silero(
    *,
    speaker: str,
    lines: list[str],
    work_dir: Path,
    out_path: Path,
) -> float:
    """Озвучивает реплики голосом Silero и склеивает WAV с паузами."""
    model = _load_silero_model()
    parts: list[Path] = []
    for i, line in enumerate(lines):
        text = (line or "").strip()
        if not text:
            continue
        try:
            audio = model.apply_tts(text=text, speaker=speaker, sample_rate=48000)
        except TypeError:
            # Некоторые сборки silero не принимают sample_rate/speaker в apply_tts.
            audio = model.apply_tts(text=text, speaker=speaker)
        except Exception as exc:  # noqa: BLE001
            raise SpeechError(f"Silero ({speaker}) не озвучил текст: {type(exc).__name__}: {str(exc)[:160]}") from None
        part = work_dir / f"silero_{speaker}_{i:03d}.wav"
        _write_silero_wav(audio, 48000, part)
        parts.append(part)
    if not parts:
        raise SpeechError("Silero не получил текста для озвучки")
    try:
        return _concat_wavs(parts, out_path, gap_sec=0.24, lead_sec=0.12, tail_sec=0.42)
    finally:
        for p in parts:
            try:
                p.unlink()
            except OSError:
                pass


def _synth_with_voice(
    *,
    voice: str,
    lines: list[str],
    exe: Path,
    espeak_data: Path | None,
    voices_dir: Path,
    work_dir: Path,
    out_path: Path,
    length_scale: float,
    timeout: float,
) -> float:
    model, cfg = ensure_voice(voice, voices_dir=voices_dir)
    parts: list[Path] = []
    for i, line in enumerate(lines):
        part = work_dir / f"{voice}_{i:03d}.wav"
        _run_piper_line(
            exe,
            espeak_data,
            model,
            cfg,
            line,
            part,
            length_scale=length_scale,
            timeout=timeout,
        )
        parts.append(part)
    try:
        return _concat_wavs(parts, out_path)
    finally:
        for p in parts:
            try:
                p.unlink()
            except OSError:
                pass


def synthesize(
    text: str,
    *,
    voice: str | None = None,
    fallback: str | None = None,
    engine: str | None = None,
    out_path: str | os.PathLike[str] | None = None,
    work_dir: str | os.PathLike[str] | None = None,
    voices_dir: str | os.PathLike[str] | None = None,
    piper_bin: str | None = None,
    length_scale: float = 0.95,
    timeout: float = 240.0,
    normalize: bool = True,
    edge_voice: str | None = None,
    edge_rate: str | None = None,
    edge_pitch: str | None = None,
    allow_fallback: bool = True,
) -> dict[str, Any]:
    """Озвучивает текст: edge-tts → Silero v5_ru → Piper.

    edge-tts получает исходный текст (числа и даты цифрами он читает сам);
    Silero/Piper — нормализованный (числа словами). При allow_fallback=False
    используется только выбранный движок (для голосовой лаборатории).
    Возвращает ``{"path", "voice", "engine", "fallbackUsed", "duration", "lines", "chars"}``.
    """
    raw_text = re.sub(r"\s+", " ", (text or "").strip())
    if not raw_text:
        raise SpeechError("Пустой текст для озвучки")

    engine_name = (engine or default_engine()).lower()
    if work_dir is not None:
        wdir = Path(work_dir)
        wdir.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="tts_", dir=str(wdir)))
    else:
        run_dir = Path(tempfile.mkdtemp(prefix="tztts_"))
    if out_path is None:
        out = Path(tempfile.mkstemp(prefix="tzvoice_", suffix=".wav")[1])
    else:
        out = Path(out_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)

    want_edge = engine_name in ("auto", "edge")
    want_silero = engine_name in ("auto", "edge", "silero")
    want_piper = engine_name in ("auto", "edge", "silero", "piper")
    # Если fallback запрещён, используется только выбранный движок (для голосовой лаборатории).
    if not allow_fallback:
        if engine_name in ("auto", "edge"):
            want_silero = False
            want_piper = False
        elif engine_name == "silero":
            want_piper = False

    errors: list[str] = []
    try:
        if want_edge:
            rate = _edge_rate(edge_rate)
            pitch = _edge_pitch(edge_pitch)
            try:
                duration, used_voice, fb_voice = _synth_with_edge(
                    text=raw_text,
                    work_dir=run_dir,
                    out_path=out,
                    edge_voice=edge_voice,
                    rate=rate,
                    pitch=pitch,
                    volume=_edge_volume(),
                    timeout=timeout,
                )
                return {
                    "path": str(out),
                    "voice": f"edge:{used_voice}",
                    "engine": "edge",
                    "fallbackUsed": fb_voice,
                    "duration": round(duration, 3),
                    "lines": 1,
                    "chars": len(raw_text),
                    "rate": rate,
                    "pitch": pitch,
                }
            except Exception as exc:  # noqa: BLE001 — edge-tts не должен ронять эфир
                errors.append(f"edge: {exc}")
                _log(f"edge-tts недоступен ({str(exc)[:200]})" + (", пробую Silero" if want_silero else ""))

        fallback_text: str | None = None
        if want_silero:
            try:
                fallback_text = normalize_for_tts(raw_text) if normalize else raw_text
                lines = split_tts_lines(fallback_text, max_len=350)
                if not lines:
                    raise SpeechError("Пустой текст после нормализации")
                speaker = _resolve_silero_voice(voice)
                duration = _synth_with_silero(speaker=speaker, lines=lines, work_dir=run_dir, out_path=out)
                return {
                    "path": str(out),
                    "voice": f"silero:{speaker}",
                    "engine": "silero",
                    "fallbackUsed": bool(errors),
                    "duration": round(duration, 3),
                    "lines": len(lines),
                    "chars": len(fallback_text),
                }
            except Exception as exc:  # noqa: BLE001 — Silero не должен ронять новости
                errors.append(f"silero: {exc}")
                _log(f"Silero недоступен ({str(exc)[:200]})" + (", пробую Piper" if want_piper else ""))

        if want_piper:
            if fallback_text is None:
                fallback_text = normalize_for_tts(raw_text) if normalize else raw_text
            lines = split_tts_lines(fallback_text)
            if not lines:
                raise SpeechError("Пустой текст после нормализации")
            exe, espeak_data = ensure_piper(piper_bin)
            vdir = Path(voices_dir) if voices_dir is not None else config.voices_dir()
            piper_voice = voice if voice in VALID_VOICES else PRIMARY_VOICE
            piper_fallback = fallback if fallback in VALID_VOICES else FALLBACK_VOICE
            candidates = [piper_voice]
            if piper_fallback and piper_fallback != piper_voice:
                candidates.append(piper_fallback)
            used_voice = ""
            duration = 0.0
            for cand in candidates:
                try:
                    duration = _synth_with_voice(
                        voice=cand,
                        lines=lines,
                        exe=exe,
                        espeak_data=espeak_data,
                        voices_dir=vdir,
                        work_dir=run_dir,
                        out_path=out,
                        length_scale=length_scale,
                        timeout=timeout,
                    )
                    used_voice = cand
                    break
                except Exception as exc:  # noqa: BLE001 — нужна попытка запасного голоса
                    errors.append(f"{cand}: {exc}")
                    if cand != candidates[-1]:
                        _log(f"Голос {cand} недоступен ({str(exc)[:180]}), пробую {candidates[-1]}")
            if not used_voice:
                raise SpeechError("Не удалось озвучить текст: " + "; ".join(errors))
            return {
                "path": str(out),
                "voice": used_voice,
                "engine": "piper",
                "fallbackUsed": bool(errors) or used_voice != piper_voice,
                "duration": round(duration, 3),
                "lines": len(lines),
                "chars": len(fallback_text),
            }
        raise SpeechError("Не удалось озвучить текст: " + ("; ".join(errors) or f"движок {engine_name} недоступен"))
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def synthesize_dialogue(
    turns: list[dict[str, Any]],
    *,
    voices: dict[str, str] | None = None,
    engine: str | None = None,
    out_path: str | os.PathLike[str] | None = None,
    work_dir: str | os.PathLike[str] | None = None,
    voices_dir: str | os.PathLike[str] | None = None,
    piper_bin: str | None = None,
    length_scale: float = 0.95,
    timeout: float = 240.0,
    normalize: bool = True,
    edge_voices: dict[str, str] | None = None,
    edge_rate: str | None = None,
    edge_pitch: str | None = None,
    allow_fallback: bool = True,
) -> dict[str, Any]:
    """Озвучивает диалог двух ведущих (A/B) или монолог; склеивает реплики с паузами.

    edge-tts получает исходные реплики (числа цифрами), Silero/Piper — нормализованные.
    """
    clean_raw: list[tuple[str, str]] = []
    for turn in turns or []:
        if not isinstance(turn, dict):
            continue
        role = str(turn.get("speaker") or turn.get("role") or "A").strip().upper()[:1]
        if role not in ("A", "B"):
            role = "A"
        raw = re.sub(r"\s+", " ", str(turn.get("text") or "")).strip()
        if raw:
            clean_raw.append((role, raw))
    if not clean_raw:
        raise SpeechError("Пустой диалог для озвучки")

    engine_name = (engine or default_engine()).lower()
    if work_dir is not None:
        wdir = Path(work_dir)
        wdir.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="ttsd_", dir=str(wdir)))
    else:
        run_dir = Path(tempfile.mkdtemp(prefix="tzttsd_"))
    if out_path is None:
        out = Path(tempfile.mkstemp(prefix="tzdialog_", suffix=".wav")[1])
    else:
        out = Path(out_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)

    total_chars = sum(len(t) for _, t in clean_raw)
    roles = sorted({r for r, _ in clean_raw})
    want_edge = engine_name in ("auto", "edge")
    want_silero = engine_name in ("auto", "edge", "silero")
    want_piper = engine_name in ("auto", "edge", "silero", "piper")
    if not allow_fallback:
        if engine_name in ("auto", "edge"):
            want_silero = False
            want_piper = False
        elif engine_name == "silero":
            want_piper = False

    errors: list[str] = []
    try:
        if want_edge:
            rate = _edge_rate(edge_rate)
            pitch = _edge_pitch(edge_pitch)
            try:
                duration, used_map, fb_voice = _synth_with_edge_dialogue(
                    clean=clean_raw,
                    roles=roles,
                    explicit_voices=edge_voices,
                    work_dir=run_dir,
                    out_path=out,
                    rate=rate,
                    pitch=pitch,
                    volume=_edge_volume(),
                    timeout=timeout,
                )
                used = "+".join(f"edge:{used_map[r]}" for r in roles if r in used_map)
                return {
                    "path": str(out),
                    "voice": used[:120],
                    "engine": "edge",
                    "fallbackUsed": fb_voice,
                    "duration": round(duration, 3),
                    "lines": len(clean_raw),
                    "turns": len(clean_raw),
                    "chars": total_chars,
                    "rate": rate,
                    "pitch": pitch,
                }
            except Exception as exc:  # noqa: BLE001
                errors.append(f"edge: {exc}")
                _log(f"edge-tts (диалог) недоступен ({str(exc)[:200]})" + (", пробую Silero" if want_silero else ""))

        fallback_clean: list[tuple[str, str]] | None = None

        def _fallback_turns() -> list[tuple[str, str]]:
            nonlocal fallback_clean
            if fallback_clean is None:
                fallback_clean = [
                    (role, normalize_for_tts(raw) if normalize else raw)
                    for role, raw in clean_raw
                ]
                fallback_clean = [(role, text) for role, text in fallback_clean if text]
            return fallback_clean

        if want_silero:
            try:
                clean = _fallback_turns()
                if not clean:
                    raise SpeechError("Пустой диалог после нормализации")
                if len(roles) == 1:
                    only = roles[0]
                    speaker_map = {only: _resolve_silero_voice((voices or {}).get(only))}
                else:
                    speaker_map = {
                        role: _resolve_silero_voice((voices or {}).get(role), role=role)
                        for role in roles
                    }
                parts: list[Path] = []
                for i, (role, text) in enumerate(clean):
                    part = run_dir / f"turn_{i:03d}.wav"
                    _synth_with_silero(
                        speaker=speaker_map[role],
                        lines=[text],
                        work_dir=run_dir,
                        out_path=part,
                    )
                    parts.append(part)
                duration = _concat_wavs(parts, out, gap_sec=0.30, lead_sec=0.14, tail_sec=0.45)
                used = "+".join(f"silero:{speaker_map[r]}" for r in roles if r in speaker_map)
                return {
                    "path": str(out),
                    "voice": used[:120],
                    "engine": "silero",
                    "fallbackUsed": bool(errors),
                    "duration": round(duration, 3),
                    "lines": len(clean),
                    "turns": len(clean),
                    "chars": total_chars,
                }
            except Exception as exc:  # noqa: BLE001
                errors.append(f"silero: {exc}")
                _log(f"Silero (диалог) недоступен ({str(exc)[:200]})" + (", пробую Piper" if want_piper else ""))

        if want_piper:
            clean = _fallback_turns()
            if not clean:
                raise SpeechError("Пустой диалог после нормализации")
            exe, espeak_data = ensure_piper(piper_bin)
            vdir = Path(voices_dir) if voices_dir is not None else config.voices_dir()
            piper_map = {
                "A": ((voices or {}).get("A") if (voices or {}).get("A") in VALID_VOICES else PIPER_DIALOGUE_VOICES["A"]),
                "B": ((voices or {}).get("B") if (voices or {}).get("B") in VALID_VOICES else PIPER_DIALOGUE_VOICES["B"]),
            }
            parts = []
            for i, (role, text) in enumerate(clean):
                part = run_dir / f"turn_piper_{i:03d}.wav"
                _synth_with_voice(
                    voice=piper_map[role],
                    lines=split_tts_lines(text),
                    exe=exe,
                    espeak_data=espeak_data,
                    voices_dir=vdir,
                    work_dir=run_dir,
                    out_path=part,
                    length_scale=length_scale,
                    timeout=timeout,
                )
                parts.append(part)
            duration = _concat_wavs(parts, out, gap_sec=0.30, lead_sec=0.14, tail_sec=0.45)
            used = "+".join(piper_map[r] for r in roles)
            return {
                "path": str(out),
                "voice": used[:120],
                "engine": "piper",
                "fallbackUsed": bool(errors),
                "duration": round(duration, 3),
                "lines": len(clean),
                "turns": len(clean),
                "chars": total_chars,
            }

        raise SpeechError("Не удалось озвучить диалог: " + ("; ".join(errors) or f"движок {engine_name} недоступен"))
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)
