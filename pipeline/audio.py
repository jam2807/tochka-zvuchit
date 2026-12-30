"""Аудио-операции на ffmpeg/ffprobe: проверка, нормализация, сборка капсул.

Речь: 48 кГц моно AAC 96 кбит/с с тихим музыкальным фоном (−23 дБ относительно голоса).
Музыка: 48 кГц стерео AAC 96 кбит/с, громкость около -16 LUFS.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from . import config

AAC_MAGIC = b"ftyp"


class AudioError(RuntimeError):
    pass


def _run(cmd: list[str], *, timeout: float = 240.0) -> tuple[str, str]:
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except FileNotFoundError:
        raise AudioError(f"Не найден исполняемый файл: {cmd[0]}") from None
    except subprocess.TimeoutExpired:
        raise AudioError(f"Команда {Path(cmd[0]).name} не завершилась за {timeout:.0f} с") from None
    stdout = proc.stdout.decode("utf-8", errors="replace")
    stderr = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        tail = " | ".join(line.strip() for line in stderr.strip().splitlines()[-4:])
        raise AudioError(f"{Path(cmd[0]).name} завершился с кодом {proc.returncode}: {tail[:500]}")
    return stdout, stderr


def ffmpeg() -> str:
    return config.ffmpeg_bin()


def ffprobe() -> str:
    return config.ffprobe_bin()


def has_ftyp(path: str | os.PathLike[str]) -> bool:
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
    except OSError:
        return False
    return len(head) >= 8 and head[4:8] == AAC_MAGIC


def probe(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Возвращает длительность и параметры первого аудиопотока."""
    p = Path(path)
    if not p.is_file():
        raise AudioError(f"Файл не найден: {p}")
    cmd = [
        ffprobe(),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(p),
    ]
    stdout, _ = _run(cmd, timeout=60.0)
    try:
        data = json.loads(stdout)
    except Exception:
        raise AudioError(f"ffprobe вернул некорректный JSON для {p.name}") from None
    streams = [s for s in (data.get("streams") or []) if s.get("codec_type") == "audio"]
    if not streams:
        raise AudioError(f"В файле {p.name} нет аудиопотока")
    audio = streams[0]
    fmt = data.get("format") or {}

    def _float(value: Any, default: float = 0.0) -> float:
        try:
            out = float(value)
            return out if out == out else default  # NaN guard
        except (TypeError, ValueError):
            return default

    def _int(value: Any, default: int = 0) -> int:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default

    duration = _float(fmt.get("duration"), 0.0) or _float(audio.get("duration"), 0.0)
    size = _int(fmt.get("size"), p.stat().st_size)
    return {
        "path": str(p),
        "format": str(fmt.get("format_name") or ""),
        "duration": duration,
        "size": size,
        "bit_rate": _int(fmt.get("bit_rate")),
        "codec": str(audio.get("codec_name") or ""),
        "sample_rate": _int(audio.get("sample_rate")),
        "channels": _int(audio.get("channels")),
        "stream_bit_rate": _int(audio.get("bit_rate")),
    }


_LOUDNORM_KEYS = (
    "input_i",
    "input_tp",
    "input_lra",
    "input_thresh",
    "output_i",
    "output_tp",
    "output_lra",
    "output_thresh",
    "target_offset",
)


def _parse_float(value: Any) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return float("-inf")
    return f if f == f else float("-inf")


def loudnorm_measure(
    path: str | os.PathLike[str],
    *,
    target_i: float = -16.0,
    target_tp: float = -1.5,
    target_lra: float = 9.0,
    timeout: float = 300.0,
) -> dict[str, float]:
    """Измеряет интегрированную громкость через loudnorm (print_format=json)."""
    flt = f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json"
    cmd = [ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", flt, "-f", "null", "-"]
    _, stderr = _run(cmd, timeout=timeout)
    # В stderr несколько блоков; нужен последний JSON с input_i.
    matches = list(re.finditer(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, re.DOTALL))
    if not matches:
        raise AudioError(f"Не удалось измерить громкость {Path(path).name}")
    try:
        raw = json.loads(matches[-1].group(0))
    except Exception:
        raise AudioError(f"Некорректный JSON loudnorm для {Path(path).name}") from None
    result: dict[str, float] = {}
    for key in _LOUDNORM_KEYS:
        if key in raw:
            result[key] = _parse_float(raw[key])
    if "input_i" not in result:
        raise AudioError("loudnorm не вернул input_i")
    return result


def volumedetect(path: str | os.PathLike[str], *, timeout: float = 300.0) -> dict[str, float]:
    cmd = [ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"]
    _, stderr = _run(cmd, timeout=timeout)
    out: dict[str, float] = {}
    m = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", stderr)
    if m:
        out["mean_volume"] = float(m.group(1))
    m = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", stderr)
    if m:
        out["max_volume"] = float(m.group(1))
    if "mean_volume" not in out or "max_volume" not in out:
        raise AudioError(f"volumedetect не вернул уровни для {Path(path).name}")
    return out


# ---------------------------------------------------------------------------
# Speech capsules
# ---------------------------------------------------------------------------


def build_capsule_audio(
    voice_wav: str | os.PathLike[str],
    out_m4a: str | os.PathLike[str],
    *,
    bed_path: str | os.PathLike[str] | None = None,
    min_duration: float = 10.2,
    max_duration: float = 118.0,
) -> dict[str, Any]:
    """Собирает капсулу: голос + тихий музыкальный фон -> AAC 96k моно .m4a."""
    voice = Path(voice_wav)
    out = Path(out_m4a)
    if not voice.is_file():
        raise AudioError(f"Нет голосового файла: {voice}")
    out.parent.mkdir(parents=True, exist_ok=True)
    vinfo = probe(voice)
    vdur = vinfo["duration"]
    if vdur <= 0.2:
        raise AudioError("Слишком короткая озвучка")
    if vdur > max_duration - 0.6:
        raise AudioError(f"Озвучка слишком длинная: {vdur:.1f} с (лимит {max_duration - 0.6:.0f} с)")

    target = max(vdur + 0.65, min_duration)
    target = min(target, max_duration)
    tail = max(0.0, target - vdur)
    if tail > 0.01:
        apad = f",apad=pad_dur={tail:.3f},atrim=0:{target:.3f}"
    else:
        apad = f",atrim=0:{target:.3f}"
    # Нейроголосам edge-tts не нужен тяжёлый компрессор: только лёгкий фильтр низа,
    # чтобы сохранить естественную динамику и мягкий тембр.
    voice_chain = (
        "[0:a]aresample=48000,highpass=f=70"
        f"{apad},asetpts=PTS-STARTPTS[voice]"
    )

    bed = Path(bed_path) if bed_path else (config.FALLBACK_DIR / "loop.m4a")
    use_bed = bed.is_file()
    base_cmd: list[str] = [ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(voice)]
    if use_bed:
        base_cmd += ["-stream_loop", "-1", "-i", str(bed)]

    def _encode(target_i: float) -> None:
        if use_bed:
            fade_out_start = max(0.0, target - 0.8)
            filter_complex = (
                voice_chain
                + ";"
                + "[1:a]aresample=48000,volume=0.07,"
                + "afade=t=in:st=0:d=0.8,"
                + f"afade=t=out:st={fade_out_start:.3f}:d=1.0[bed];"
                + "[voice][bed]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                + f"alimiter=limit=0.95,loudnorm=I={target_i}:TP=-1.5:LRA=9,aresample=48000[a]"
            )
        else:
            filter_complex = (
                voice_chain + f";[voice]alimiter=limit=0.95,loudnorm=I={target_i}:TP=-1.5:LRA=9,aresample=48000[a]"
            )
        cmd = base_cmd + [
            "-filter_complex",
            filter_complex,
            "-map",
            "[a]",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-movflags",
            "+faststart",
            "-f",
            "ipod",
            str(out),
        ]
        _run(cmd, timeout=300.0)

    # AAC может поднять истинный пик после limiter/loudnorm, поэтому проверяем
    # готовый файл и при необходимости перекодируем чуть тише (в пределах QA).
    target_i = -16.0
    for attempt in range(3):
        _encode(target_i)
        try:
            enc = loudnorm_measure(out, target_i=-16.0, target_tp=-1.5, target_lra=9.0, timeout=180.0)
        except AudioError:
            break
        tp = enc.get("input_tp", -99.0)
        if tp <= 0.0 or attempt >= 2:
            break
        drop = (tp - 0.0) + 0.3
        new_target = max(-21.0, target_i - drop)
        if new_target >= target_i - 0.01:
            break
        target_i = new_target
    return probe(out)


def build_preview_audio(
    voice_wav: str | os.PathLike[str],
    out_m4a: str | os.PathLike[str],
) -> dict[str, Any]:
    """Голосовая проба для лаборатории: тот же голос и тракт, но без подложки и паддинга.

    Нужна, чтобы в админке слышать чистый тембр/темп/тон без музыкального фона;
    кодирование и нормализация громкости — как у эфирной капсулы (AAC 96k моно).
    """
    voice = Path(voice_wav)
    out = Path(out_m4a)
    if not voice.is_file():
        raise AudioError(f"Нет голосового файла: {voice}")
    info = probe(voice)
    if info["duration"] <= 0.2:
        raise AudioError("Слишком короткая озвучка для пробы")
    out.parent.mkdir(parents=True, exist_ok=True)
    filter_complex = (
        "[0:a]aresample=48000,highpass=f=70,"
        "alimiter=limit=0.95,loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000[a]"
    )
    cmd = [
        ffmpeg(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(voice),
        "-filter_complex",
        filter_complex,
        "-map",
        "[a]",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-ar",
        "48000",
        "-ac",
        "1",
        "-movflags",
        "+faststart",
        "-f",
        "ipod",
        str(out),
    ]
    _run(cmd, timeout=180.0)
    return probe(out)


def qa_capsule(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Проверяет капсулу перед загрузкой. Бросает AudioError при проблемах."""
    p = Path(path)
    info = probe(p)
    errors: list[str] = []
    dur = info["duration"]
    if not (9.9 <= dur <= 120.0):
        errors.append(f"длительность {dur:.2f} с вне 10..120")
    if info["channels"] != 1:
        errors.append(f"каналов {info['channels']} вместо 1")
    if info["sample_rate"] != 48000:
        errors.append(f"частота {info['sample_rate']} вместо 48000")
    if not info["codec"].startswith("aac"):
        errors.append(f"кодек {info['codec']} вместо AAC")
    if not has_ftyp(p):
        errors.append("нет ftyp-заголовка MP4/M4A")
    if not (8000 <= p.stat().st_size <= 1_800_000):
        errors.append(f"размер {p.stat().st_size} байт вне 8 КБ..1.8 МБ")
    vol = volumedetect(p)
    if vol["mean_volume"] < -42.0:
        errors.append(f"слишком тихо: mean {vol['mean_volume']} dB")
    if vol["max_volume"] < -20.0:
        errors.append(f"нет сигнала: max {vol['max_volume']} dB")
    if vol["max_volume"] > 0.5:
        errors.append(f"клиппинг: max {vol['max_volume']} dB")
    try:
        ln = loudnorm_measure(p)
        if ln["input_i"] < -24.0 or ln["input_i"] > -10.0:
            errors.append(f"громкость {ln['input_i']:.1f} LUFS вне -24..-10")
        if ln.get("input_tp", -99.0) > 0.3:
            errors.append(f"true peak {ln['input_tp']:.1f} dBTP выше 0.3")
    except AudioError as exc:
        errors.append(f"не удалось измерить громкость: {exc}")
    if errors:
        raise AudioError(f"QA капсулы {p.name}: " + "; ".join(errors))
    return {**info, **vol}


# ---------------------------------------------------------------------------
# Music
# ---------------------------------------------------------------------------


def transcode_music(
    input_path: str | os.PathLike[str],
    out_m4a: str | os.PathLike[str],
    *,
    target_lufs: float = -16.0,
    target_tp: float = -1.5,
    target_lra: float = 9.0,
    bitrate: str = "96k",
    timeout: float = 420.0,
) -> dict[str, Any]:
    """Двухпроходная нормализация громкости и перекодирование в AAC 96k stereo."""
    src = Path(input_path)
    out = Path(out_m4a)
    if not src.is_file():
        raise AudioError(f"Нет исходника: {src}")
    out.parent.mkdir(parents=True, exist_ok=True)

    def _encode(filter_str: str) -> None:
        cmd = [
            ffmpeg(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-vn",
            "-af",
            filter_str,
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            bitrate,
            "-movflags",
            "+faststart",
            "-f",
            "ipod",
            str(out),
        ]
        _run(cmd, timeout=timeout)

    def _measure_encoded() -> dict[str, float]:
        return loudnorm_measure(out, target_i=target_lufs, target_tp=target_tp, target_lra=target_lra, timeout=timeout)

    def _peak_safe(retry: int) -> bool:
        """Проверяет true peak после AAC и при необходимости возвращает True для повтора."""
        if retry >= 2:
            return False
        try:
            enc = _measure_encoded()
        except AudioError:
            return False
        out_tp = enc.get("input_tp", -99.0)
        out_i = enc.get("input_i", float("-inf"))
        nonlocal target_i
        # AAC-кодер может «поднять» истинный пик на 1–3 дБ относительно FLAC,
        # поэтому держим запас: если пик выше -0.8 dBTP — снижаем целевой уровень.
        if out_tp > -0.8:
            drop = (out_tp + 0.8) + 0.3
            new_target = max(target_lufs - 3.4, target_i - drop)
            if new_target < target_i - 0.05:
                target_i = new_target
                return True
        # Если пик в норме, но громкость ушла от цели — подправляем (не выше цели).
        if out_i != float("-inf") and abs(out_i - target_lufs) > 1.2 and out_tp < -1.2:
            desired = min(target_lufs, target_i + (target_lufs - out_i))
            if abs(desired - target_i) > 0.2:
                target_i = desired
                return True
        return False

    used_linear = False
    target_i = target_lufs
    try:
        m = loudnorm_measure(src, target_i=target_lufs, target_tp=target_tp, target_lra=target_lra, timeout=timeout)
        measured_i = m.get("input_i", float("-inf"))
        if measured_i == float("-inf") or measured_i < -70.0:
            raise AudioError("исходник слишком тихий/беззвучный для нормализации")
        used_linear = True
        for attempt in range(3):
            flt = (
                f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:"
                f"measured_I={measured_i:.2f}:measured_TP={m.get('input_tp', 0.0):.2f}:"
                f"measured_LRA={m.get('input_lra', 0.0):.2f}:measured_thresh={m.get('input_thresh', -99.0):.2f}:"
                f"offset={m.get('target_offset', 0.0):.2f}:linear=true:print_format=summary"
            )
            _encode(flt)
            if not _peak_safe(attempt):
                break
    except AudioError:
        used_linear = False
    if not used_linear or not out.is_file() or out.stat().st_size < 1000:
        # Мягкий запасной вариант: однопроходный loudnorm с проверкой пика после AAC.
        target_i = target_lufs
        _encode(f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=summary")
        try:
            if _peak_safe(0):
                _encode(f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=summary")
        except AudioError:
            pass
    return probe(out)


def qa_music(
    path: str | os.PathLike[str],
    *,
    min_duration: float = 8.0,
    max_duration: float = 600.0,
    target_lufs: float = -16.0,
) -> dict[str, Any]:
    """Проверяет музыкальный трек. Бросает AudioError при проблемах."""
    p = Path(path)
    info = probe(p)
    errors: list[str] = []
    dur = info["duration"]
    if not (min_duration <= dur <= max_duration):
        errors.append(f"длительность {dur:.1f} с вне {min_duration:.0f}..{max_duration:.0f}")
    if info["channels"] != 2:
        errors.append(f"каналов {info['channels']} вместо 2")
    if info["sample_rate"] not in (44100, 48000):
        errors.append(f"частота {info['sample_rate']} не 44.1/48 кГц")
    if not info["codec"].startswith("aac"):
        errors.append(f"кодек {info['codec']} вместо AAC")
    if not has_ftyp(p):
        errors.append("нет ftyp-заголовка MP4/M4A")
    if p.stat().st_size < 12000:
        errors.append("файл подозрительно маленький")
    vol = volumedetect(p)
    if vol["mean_volume"] < -40.0:
        errors.append(f"слишком тихо: mean {vol['mean_volume']} dB")
    if vol["mean_volume"] > -8.0:
        errors.append(f"подозрительно громко: mean {vol['mean_volume']} dB")
    if vol["max_volume"] > 0.0:
        errors.append(f"клиппинг: max {vol['max_volume']} dB")
    ln = loudnorm_measure(p, target_i=target_lufs)
    li = ln["input_i"]
    if li < target_lufs - 3.5 or li > target_lufs + 3.5:
        errors.append(f"громкость {li:.1f} LUFS вне {target_lufs - 3.5:.1f}..{target_lufs + 3.5:.1f}")
    tp = ln.get("input_tp", -99.0)
    if tp > -0.05:
        errors.append(f"true peak {tp:.1f} dBTP выше -0.05")
    if errors:
        raise AudioError(f"QA музыки {p.name}: " + "; ".join(errors))
    return {**info, **vol, "lufs": round(li, 1), "true_peak": tp}
