"""Озвучка текста через Piper CLI: голос dmitri, запасной — denis.

Пакеты Python piper не используются (на Windows они падают). Скачиваем
официальный релиз Piper и голоса rhasspy/piper-voices, конфиг голоса чистим
от многокодовых фонем, из-за которых падает русский dmitri.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import wave
import zipfile
from pathlib import Path
from typing import Any

from . import api, config
from .textnorm import normalize_for_tts, split_tts_lines

PRIMARY_VOICE = "dmitri"
FALLBACK_VOICE = "denis"
VALID_VOICES = ("dmitri", "denis")

# Silero TTS v5_ru (CC BY-NC 4.0) — основной движок; Piper остаётся техническим fallback.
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
    return (config.env("TZ_TTS_ENGINE", "auto") or "auto").strip().lower()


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
) -> dict[str, Any]:
    """Озвучивает текст: Silero v5_ru (основной), при сбое — Piper.

    Возвращает ``{"path", "voice", "engine", "fallbackUsed", "duration", "lines", "chars"}``.
    """
    source = normalize_for_tts(text) if normalize else (text or "").strip()
    lines = split_tts_lines(source)
    if not lines:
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

    errors: list[str] = []
    try:
        if engine_name in ("auto", "silero"):
            try:
                speaker = _resolve_silero_voice(voice)
                duration = _synth_with_silero(speaker=speaker, lines=lines, work_dir=run_dir, out_path=out)
                return {
                    "path": str(out),
                    "voice": f"silero:{speaker}",
                    "engine": "silero",
                    "fallbackUsed": False,
                    "duration": round(duration, 3),
                    "lines": len(lines),
                    "chars": len(source),
                }
            except Exception as exc:  # noqa: BLE001 — Silero не должен ронять новости
                errors.append(f"silero: {exc}")
                _log(f"Silero недоступен ({str(exc)[:200]}), пробую Piper")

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
            "chars": len(source),
        }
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
) -> dict[str, Any]:
    """Озвучивает диалог двух ведущих (A/B) или монолог; склеивает реплики с паузами."""
    clean: list[tuple[str, str]] = []
    for turn in turns or []:
        if not isinstance(turn, dict):
            continue
        role = str(turn.get("speaker") or turn.get("role") or "A").strip().upper()[:1]
        if role not in ("A", "B"):
            role = "A"
        raw = str(turn.get("text") or "")
        text = normalize_for_tts(raw) if normalize else raw.strip()
        if text:
            clean.append((role, text))
    if not clean:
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

    total_chars = sum(len(t) for _, t in clean)
    roles = sorted({r for r, _ in clean})
    errors: list[str] = []
    try:
        if engine_name in ("auto", "silero"):
            try:
                speaker_map = {role: _resolve_silero_voice((voices or {}).get(role), role=role) for role in roles}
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
                used = "+".join(f"silero:{speaker_map[r]}" for r in roles)
                return {
                    "path": str(out),
                    "voice": used[:40],
                    "engine": "silero",
                    "fallbackUsed": False,
                    "duration": round(duration, 3),
                    "lines": len(clean),
                    "turns": len(clean),
                    "chars": total_chars,
                }
            except Exception as exc:  # noqa: BLE001
                errors.append(f"silero: {exc}")
                _log(f"Silero (диалог) недоступен ({str(exc)[:200]}), пробую Piper")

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
            "voice": used[:40],
            "engine": "piper",
            "fallbackUsed": bool(errors),
            "duration": round(duration, 3),
            "lines": len(clean),
            "turns": len(clean),
            "chars": total_chars,
        }
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)
