# -*- coding: utf-8 -*-
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import speech


def _tar_bytes(entries: list[tuple[str, str, bytes | str]]) -> bytes:
    """entries: (name, kind, payload_or_linkname); kind = file|symlink|hardlink."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, kind, payload in entries:
            info = tarfile.TarInfo(name)
            if kind == "file":
                data = payload if isinstance(payload, bytes) else payload.encode("utf-8")
                info.size = len(data)
                info.mode = 0o755
                tf.addfile(info, io.BytesIO(data))
            else:
                info.type = tarfile.SYMTYPE if kind == "symlink" else tarfile.LNKTYPE
                info.linkname = str(payload)
                tf.addfile(info)
    return buf.getvalue()


class TarExtractionTests(unittest.TestCase):
    def _extract(self, data: bytes, tmp: str) -> Path:
        archive = Path(tmp) / "a.tar.gz"
        archive.write_bytes(data)
        dest = Path(tmp) / "out"
        dest.mkdir()
        speech._safe_extract_tar(archive, dest)
        return dest

    def test_allows_relative_symlink_inside_archive(self):
        data = _tar_bytes(
            [
                ("piper/libreal.so.1", "file", b"library-bytes"),
                ("piper/libreal.so", "symlink", "libreal.so.1"),
                ("piper/piper", "file", b"#!/bin/sh\n"),
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            dest = self._extract(data, tmp)
            link = dest / "piper" / "libreal.so"
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.read_bytes(), b"library-bytes")
            self.assertTrue((dest / "piper" / "piper").is_file())

    def test_rejects_symlink_escape(self):
        for link in ("../outside", "/etc/passwd", "../../outside"):
            data = _tar_bytes([("lib.so", "symlink", link)])
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(speech.SpeechError, msg=link):
                    self._extract(data, tmp)

    def test_rejects_path_traversal_and_hardlink_escape(self):
        data = _tar_bytes([("../evil.txt", "file", b"x")])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(speech.SpeechError):
                self._extract(data, tmp)
        data2 = _tar_bytes([("piper/hl", "hardlink", "../secret")])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(speech.SpeechError):
                self._extract(data2, tmp)


class VoiceConfigTests(unittest.TestCase):
    def test_voice_urls(self):
        model, cfg = speech._voice_urls("dmitri")
        self.assertEqual(
            model,
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx",
        )
        self.assertEqual(cfg, model + ".json")
        model_d, cfg_d = speech._voice_urls("denis")
        self.assertIn("/denis/medium/ru_RU-denis-medium.onnx", model_d)
        self.assertEqual(cfg_d, model_d + ".json")

    def test_sanitize_voice_config_removes_multicodepoint_phonemes(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            raw = {
                "audio": {"sample_rate": 22050},
                "phoneme_id_map": {
                    "_": [0],
                    "^": [1],
                    "$": [2],
                    "а": [10],
                    "a": [11],
                    "aɪ": [12],
                    "aʊ": [13],
                    "ɔɪ": [14],
                    "eɪ": [15],
                    "oʊ": [16],
                    "": [99],
                },
            }
            raw_path = td / "raw.json"
            raw_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            out_path = td / "clean.tz.json"
            speech._sanitize_voice_config(raw_path, out_path)

            clean = json.loads(out_path.read_text(encoding="utf-8"))
            pm = clean["phoneme_id_map"]
            self.assertEqual(set(pm), {"_", "^", "$", "а", "a"})
            self.assertEqual(clean["audio"], {"sample_rate": 22050})
            # Исходный конфиг не изменяется.
            self.assertIn("aɪ", json.loads(raw_path.read_text(encoding="utf-8"))["phoneme_id_map"])

    def test_ensure_voice_uses_cache_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            vdir = Path(tmp)
            model = vdir / "ru_RU-dmitri-medium.onnx"
            model.write_bytes(b"x" * 1_000_001)
            cfg = vdir / "ru_RU-dmitri-medium.onnx.json"
            cfg.write_text(
                json.dumps(
                    {"phoneme_id_map": {"а": [1], "eɪ": [2]}, "padding": "x" * 600},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            got_model, got_cfg = speech.ensure_voice("dmitri", voices_dir=vdir)
            self.assertEqual(got_model, model)
            self.assertTrue(got_cfg.name.endswith(".tz.json"))
            self.assertEqual(set(json.loads(got_cfg.read_text(encoding="utf-8"))["phoneme_id_map"]), {"а"})

    def test_unknown_voice_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(speech.SpeechError):
                speech.ensure_voice("unknown", voices_dir=tmp)

    def test_ensure_piper_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "piper.exe"
            exe.write_bytes(b"fake")
            espeak = Path(tmp) / "espeak-ng-data"
            espeak.mkdir()
            got, espeak_dir = speech.ensure_piper(str(exe))
            self.assertEqual(got, exe.resolve())
            self.assertEqual(espeak_dir, espeak.resolve())
            with self.assertRaises(speech.SpeechError):
                speech.ensure_piper(str(Path(tmp) / "missing-piper.exe"))

    def test_empty_text_rejected(self):
        with self.assertRaises(speech.SpeechError):
            speech.synthesize("   ", piper_bin="nonexistent-piper-binary")

    def test_fallback_voice_when_primary_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            exe = td / "piper.exe"
            exe.write_bytes(b"fake")
            calls = []

            def fake_synth(**kwargs):
                calls.append(kwargs["voice"])
                if kwargs["voice"] == "dmitri":
                    raise speech.SpeechError("dmitri сломан")
                with wave.open(str(kwargs["out_path"]), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(22050)
                    wf.writeframes(b"\x00\x00" * 1000)
                return 0.1

            with mock.patch.object(speech, "_synth_with_voice", side_effect=fake_synth):
                result = speech.synthesize(
                    "Первое предложение. Второе предложение.",
                    voice="dmitri",
                    fallback="denis",
                    engine="piper",
                    out_path=td / "out.wav",
                    work_dir=td / "work",
                    piper_bin=str(exe),
                )
            self.assertEqual(calls, ["dmitri", "denis"])
            self.assertEqual(result["voice"], "denis")
            self.assertTrue(result["fallbackUsed"])
            self.assertEqual(result["lines"], 2)
            self.assertTrue((td / "out.wav").is_file())

    def test_fallback_not_used_when_primary_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            exe = td / "piper.exe"
            exe.write_bytes(b"fake")
            calls = []

            def fake_synth(**kwargs):
                calls.append(kwargs["voice"])
                with wave.open(str(kwargs["out_path"]), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(22050)
                    wf.writeframes(b"\x00\x00" * 1000)
                return 0.1

            with mock.patch.object(speech, "_synth_with_voice", side_effect=fake_synth):
                result = speech.synthesize(
                    "Одно предложение.",
                    voice="dmitri",
                    fallback="denis",
                    engine="piper",
                    out_path=td / "out.wav",
                    work_dir=td / "work",
                    piper_bin=str(exe),
                )
            self.assertEqual(calls, ["dmitri"])
            self.assertEqual(result["voice"], "dmitri")
            self.assertFalse(result["fallbackUsed"])


def _write_tone(path: Path, frames: int = 1600) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x00" * frames)


class SileroEngineTests(unittest.TestCase):
    def test_silero_default_voice_and_no_piper_needed(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)

            def fake_silero(*, speaker, lines, work_dir, out_path):
                self.assertEqual(speaker, "baya")
                self.assertTrue(lines)
                _write_tone(out_path)
                return 0.4

            with mock.patch.object(speech, "_synth_with_silero", side_effect=fake_silero), \
                 mock.patch.object(speech, "ensure_piper", side_effect=AssertionError("Piper must not be called")):
                res = speech.synthesize("Одно предложение.", engine="silero", out_path=td / "out.wav", work_dir=td / "work")
            self.assertEqual(res["voice"], "silero:baya")
            self.assertEqual(res["engine"], "silero")
            self.assertFalse(res["fallbackUsed"])
            self.assertTrue((td / "out.wav").is_file())

    def test_auto_falls_back_to_piper_when_silero_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            exe = td / "piper.exe"
            exe.write_bytes(b"fake")
            calls = []

            def fake_piper(**kwargs):
                calls.append(kwargs["voice"])
                _write_tone(kwargs["out_path"])
                return 0.2

            with mock.patch.object(speech, "_synth_with_edge", side_effect=speech.SpeechError("edge сломан")), \
                 mock.patch.object(speech, "_synth_with_silero", side_effect=speech.SpeechError("silero сломан")), \
                 mock.patch.object(speech, "_synth_with_voice", side_effect=fake_piper):
                res = speech.synthesize("Одно предложение.", engine="auto", out_path=td / "out.wav", work_dir=td / "work", piper_bin=str(exe))
            self.assertEqual(calls, ["dmitri"])
            self.assertEqual(res["voice"], "dmitri")
            self.assertEqual(res["engine"], "piper")
            self.assertTrue(res["fallbackUsed"])

    def test_dialogue_uses_two_silero_voices(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            spoken = []

            def fake_silero(*, speaker, lines, work_dir, out_path):
                spoken.append((speaker, lines[0]))
                _write_tone(out_path)
                return 0.3

            turns = [
                {"speaker": "A", "text": "Что это значит?"},
                {"speaker": "B", "text": "Это значит, что изменения вступят в силу."},
                {"speaker": "A", "text": "А когда?"},
            ]
            with mock.patch.object(speech, "_synth_with_silero", side_effect=fake_silero):
                res = speech.synthesize_dialogue(turns, engine="silero", out_path=td / "dialog.wav", work_dir=td / "work")
            self.assertEqual([s for s, _ in spoken], ["aidar", "baya", "aidar"])
            self.assertIn("silero:aidar", res["voice"])
            self.assertIn("silero:baya", res["voice"])
            self.assertEqual(res["engine"], "silero")
            self.assertEqual(res["turns"], 3)
            self.assertTrue((td / "dialog.wav").is_file())

    def test_dialogue_falls_back_to_piper_voices(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            exe = td / "piper.exe"
            exe.write_bytes(b"fake")
            voices = []

            def fake_piper(**kwargs):
                voices.append(kwargs["voice"])
                _write_tone(kwargs["out_path"])
                return 0.2

            turns = [
                {"speaker": "A", "text": "Первая реплика."},
                {"speaker": "B", "text": "Вторая реплика."},
            ]
            with mock.patch.object(speech, "_synth_with_edge_dialogue", side_effect=speech.SpeechError("нет edge")), \
                 mock.patch.object(speech, "_synth_with_silero", side_effect=speech.SpeechError("нет Silero")), \
                 mock.patch.object(speech, "_synth_with_voice", side_effect=fake_piper):
                res = speech.synthesize_dialogue(turns, engine="auto", out_path=td / "dialog.wav", work_dir=td / "work", piper_bin=str(exe))
            self.assertEqual(voices, ["dmitri", "denis"])
            self.assertEqual(res["voice"], "dmitri+denis")
            self.assertEqual(res["engine"], "piper")
            self.assertTrue(res["fallbackUsed"])

    def test_dialogue_voice_env_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            seen = []

            def fake_silero(*, speaker, lines, work_dir, out_path):
                seen.append(speaker)
                _write_tone(out_path)
                return 0.2

            turns = [{"speaker": "A", "text": "Первая реплика."}, {"speaker": "B", "text": "Вторая реплика."}]
            with mock.patch.dict(os.environ, {"TZ_SILERO_VOICE_A": "eugene", "TZ_SILERO_VOICE_B": "kseniya"}, clear=False), \
                 mock.patch.object(speech, "_synth_with_silero", side_effect=fake_silero):
                speech.synthesize_dialogue(turns, engine="silero", out_path=td / "d.wav", work_dir=td / "w")
            self.assertEqual(seen, ["eugene", "kseniya"])

    def test_dialogue_empty_rejected(self):
        with self.assertRaises(speech.SpeechError):
            speech.synthesize_dialogue([{"speaker": "A", "text": "   "}], engine="silero")


class EdgeEngineTests(unittest.TestCase):
    def test_default_engine_is_auto_edge_first(self):
        with mock.patch.dict(os.environ, {"TZ_TTS_ENGINE": ""}, clear=False):
            self.assertEqual(speech.default_engine(), "auto")
        with mock.patch.dict(os.environ, {"TZ_TTS_ENGINE": "piper"}, clear=False):
            self.assertEqual(speech.default_engine(), "piper")

    def test_edge_voice_resolution_and_env_overrides(self):
        clean_env = {"TZ_EDGE_VOICE": "", "TZ_EDGE_VOICE_A": "", "TZ_EDGE_VOICE_B": "", "TZ_EDGE_VOICE_FALLBACK": ""}
        with mock.patch.dict(os.environ, clean_env, clear=False):
            self.assertEqual(speech._resolve_edge_voice(), "ru-RU-DmitryNeural")
            self.assertEqual(speech._resolve_edge_voice(role="A"), "ru-RU-DmitryNeural")
            self.assertEqual(speech._resolve_edge_voice(role="B"), "en-US-AvaMultilingualNeural")
            self.assertEqual(speech._resolve_edge_voice("en-US-AvaMultilingualNeural"), "en-US-AvaMultilingualNeural")
            self.assertEqual(speech._resolve_edge_voice("aidar"), "ru-RU-DmitryNeural")
            self.assertEqual(
                speech._edge_candidates("ru-RU-DmitryNeural", role="A"),
                ["ru-RU-DmitryNeural", "en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural", "ru-RU-SvetlanaNeural"],
            )
            self.assertEqual(
                speech._edge_candidates("en-US-AvaMultilingualNeural", role="B"),
                ["en-US-AvaMultilingualNeural", "ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural", "en-US-AndrewMultilingualNeural"],
            )
            # Если в лаборатории выбран нестабильный голос, резерв — штатный голос роли.
            self.assertEqual(
                speech._edge_candidates("ru-RU-SvetlanaNeural", role="A")[:2],
                ["ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural"],
            )
            self.assertEqual(
                speech._edge_candidates("en-US-AndrewMultilingualNeural", role="B")[:2],
                ["en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural"],
            )
        with mock.patch.dict(os.environ, {"TZ_EDGE_VOICE_A": "ru-RU-SvetlanaNeural", "TZ_EDGE_VOICE_B": "en-US-AndrewMultilingualNeural", "TZ_EDGE_VOICE": "en-US-AvaMultilingualNeural"}, clear=False):
            self.assertEqual(speech._resolve_edge_voice(role="A"), "ru-RU-SvetlanaNeural")
            self.assertEqual(speech._resolve_edge_voice(role="B"), "en-US-AndrewMultilingualNeural")
            self.assertEqual(speech._resolve_edge_voice(), "en-US-AvaMultilingualNeural")

    def test_edge_rate_pitch_normalization(self):
        with mock.patch.dict(os.environ, {"TZ_EDGE_RATE": "", "TZ_EDGE_PITCH": ""}, clear=False):
            self.assertEqual(speech._edge_rate(None), "-4%")
            self.assertEqual(speech._edge_pitch(None), "-3Hz")
        self.assertEqual(speech._edge_rate("+8%"), "+8%")
        self.assertEqual(speech._edge_rate("0%"), "+0%")
        self.assertEqual(speech._edge_rate("-10"), "-10%")
        self.assertEqual(speech._edge_rate("99%"), "-4%")
        self.assertEqual(speech._edge_rate("быстро"), "-4%")
        self.assertEqual(speech._edge_pitch("-6Hz"), "-6Hz")
        self.assertEqual(speech._edge_pitch("3%"), "-3Hz")
        self.assertEqual(speech._edge_pitch("+3"), "+3Hz")

    def test_prepare_for_edge_keeps_digits_and_expands_abbreviations(self):
        src = "Площадь 3120 м², участок 4,5 га, двигатель 400 л.с., цена 20 тыс. € и 5 млн руб. № 7."
        out = speech.prepare_for_edge(src)
        self.assertIn("3120 квадратных метров", out)
        self.assertNotIn("км", out.split("3120")[0])
        self.assertIn("4,5 гектаров", out)
        self.assertIn("400 лошадиных сил", out)
        self.assertIn("20 тысяч евро", out)
        self.assertIn("5 миллионов рублей", out)
        self.assertIn("номер 7", out)
        self.assertIn("3120", out)
        self.assertIn("4,5", out)
        self.assertEqual(speech.prepare_for_edge("км²"), "квадратных километров")
        # Обычный текст с числами и датами не превращается в слова.
        text = "В 2027 году откроют центр, цены вырастут на 5-10%."
        self.assertEqual(speech.prepare_for_edge(text), text)

    def test_synthesize_uses_edge_with_raw_numbers_and_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            captured = {}

            def fake_edge(**kwargs):
                captured.update(kwargs)
                _write_tone(kwargs["out_path"])
                return 0.5, "ru-RU-DmitryNeural", False

            with mock.patch.object(speech, "_synth_with_edge", side_effect=fake_edge), \
                 mock.patch.object(speech, "ensure_piper", side_effect=AssertionError("Piper must not be called")):
                res = speech.synthesize(
                    "В 2027 году откроют центр. Подробнее — на портале Точка.бай.",
                    engine="edge",
                    out_path=td / "out.wav",
                    work_dir=td / "work",
                    edge_voice="ru-RU-DmitryNeural",
                    edge_rate="+2%",
                    edge_pitch="-5Hz",
                    timeout=30.0,
                )
            self.assertEqual(captured["text"], "В 2027 году откроют центр. Подробнее — на портале Точка.бай.")
            self.assertEqual(captured["edge_voice"], "ru-RU-DmitryNeural")
            self.assertEqual(captured["rate"], "+2%")
            self.assertEqual(captured["pitch"], "-5Hz")
            self.assertEqual(res["voice"], "edge:ru-RU-DmitryNeural")
            self.assertEqual(res["engine"], "edge")
            self.assertFalse(res["fallbackUsed"])

    def test_edge_failure_falls_back_to_silero_with_normalized_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            seen = {}

            def fake_silero(*, speaker, lines, work_dir, out_path):
                seen["speaker"] = speaker
                seen["lines"] = lines
                _write_tone(out_path)
                return 0.4

            with mock.patch.object(speech, "_synth_with_edge", side_effect=speech.SpeechError("сеть недоступна")), \
                 mock.patch.object(speech, "_synth_with_silero", side_effect=fake_silero), \
                 mock.patch.object(speech, "ensure_piper", side_effect=AssertionError("Piper must not be called")):
                res = speech.synthesize("В 2027 году откроют центр.", engine="auto", out_path=td / "out.wav", work_dir=td / "work")
            self.assertEqual(res["engine"], "silero")
            self.assertEqual(res["voice"], "silero:baya")
            self.assertTrue(res["fallbackUsed"])
            self.assertEqual(seen["speaker"], "baya")
            joined = " ".join(seen["lines"])
            self.assertNotIn("2027", joined)
            self.assertIn("две тысячи двадцать седьмом", joined)

    def test_allow_fallback_false_raises_without_silero_or_piper(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            with mock.patch.object(speech, "_synth_with_edge", side_effect=speech.SpeechError("edge недоступен")), \
                 mock.patch.object(speech, "_synth_with_silero", side_effect=AssertionError("Silero must not be called")), \
                 mock.patch.object(speech, "ensure_piper", side_effect=AssertionError("Piper must not be called")):
                with self.assertRaises(speech.SpeechError):
                    speech.synthesize(
                        "Текст пробы для лаборатории.",
                        engine="edge",
                        allow_fallback=False,
                        out_path=td / "out.wav",
                        work_dir=td / "work",
                    )
                with self.assertRaises(speech.SpeechError):
                    speech.synthesize_dialogue(
                        [{"speaker": "A", "text": "Первая реплика."}, {"speaker": "B", "text": "Вторая реплика."}],
                        engine="edge",
                        allow_fallback=False,
                        out_path=td / "d.wav",
                        work_dir=td / "work",
                    )

    def test_edge_turn_retries_then_uses_fallback_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            calls = []

            def fake_audio(text, *, voice, out_mp3, rate, pitch, volume, timeout):
                calls.append(voice)
                if voice == "ru-RU-DmitryNeural":
                    raise speech.SpeechError("обрыв соединения")
                out_mp3.write_bytes(b"mp3")

            def fake_convert(src, dst, *, timeout=120.0):
                _write_tone(dst)

            with mock.patch.object(speech, "_synth_edge_audio", side_effect=fake_audio), \
                 mock.patch.object(speech, "_mp3_to_wav", side_effect=fake_convert), \
                 mock.patch.object(speech.time, "sleep") as sleeper:
                voice, used_fallback = speech._synth_edge_turn(
                    "Текст реплики.",
                    role="A",
                    explicit_voice=None,
                    out_wav=td / "turn.wav",
                    work_dir=td,
                    index=0,
                    rate="-4%",
                    pitch="-3Hz",
                    volume="+0%",
                    timeout=10.0,
                )
            self.assertEqual(voice, "en-US-AndrewMultilingualNeural")
            self.assertTrue(used_fallback)
            self.assertEqual(calls, ["ru-RU-DmitryNeural"] * speech.EDGE_ATTEMPTS + ["en-US-AndrewMultilingualNeural"])
            self.assertEqual(sleeper.call_count, speech.EDGE_ATTEMPTS - 1)

    def test_edge_turn_unstable_primary_falls_back_to_stable_role_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            calls = []

            def fake_audio(text, *, voice, out_mp3, rate, pitch, volume, timeout):
                calls.append(voice)
                if voice in ("ru-RU-SvetlanaNeural", "en-US-AndrewMultilingualNeural"):
                    raise speech.SpeechError("ConnectionClosedBeforeAudio")
                out_mp3.write_bytes(b"mp3")

            def fake_convert(src, dst, *, timeout=120.0):
                _write_tone(dst)

            with mock.patch.object(speech, "_synth_edge_audio", side_effect=fake_audio), \
                 mock.patch.object(speech, "_mp3_to_wav", side_effect=fake_convert), \
                 mock.patch.object(speech.time, "sleep"):
                voice, used_fallback = speech._synth_edge_turn(
                    "Текст реплики.",
                    role="A",
                    explicit_voice="ru-RU-SvetlanaNeural",
                    out_wav=td / "turn.wav",
                    work_dir=td,
                    index=0,
                    rate="-4%",
                    pitch="-3Hz",
                    volume="+0%",
                    timeout=10.0,
                )
            self.assertEqual(voice, "ru-RU-DmitryNeural")
            self.assertTrue(used_fallback)
            self.assertEqual(calls, ["ru-RU-SvetlanaNeural"] * speech.EDGE_ATTEMPTS + ["ru-RU-DmitryNeural"])

    def test_edge_turn_recovers_on_retry_without_marking_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            calls = []

            def fake_audio(text, *, voice, out_mp3, rate, pitch, volume, timeout):
                calls.append(voice)
                if len(calls) == 1:
                    raise speech.SpeechError("временный обрыв")
                out_mp3.write_bytes(b"mp3")

            def fake_convert(src, dst, *, timeout=120.0):
                _write_tone(dst)

            with mock.patch.object(speech, "_synth_edge_audio", side_effect=fake_audio), \
                 mock.patch.object(speech, "_mp3_to_wav", side_effect=fake_convert), \
                 mock.patch.object(speech.time, "sleep"):
                voice, used_fallback = speech._synth_edge_turn(
                    "Текст реплики.",
                    role="B",
                    explicit_voice=None,
                    out_wav=td / "turn.wav",
                    work_dir=td,
                    index=0,
                    rate="-4%",
                    pitch="-3Hz",
                    volume="+0%",
                    timeout=10.0,
                )
            self.assertEqual(voice, "en-US-AvaMultilingualNeural")
            self.assertFalse(used_fallback)
            self.assertEqual(len(calls), 2)

    def test_dialogue_edge_passes_raw_turns_voices_and_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            captured = {}

            def fake_edge_dialogue(**kwargs):
                captured.update(kwargs)
                _write_tone(kwargs["out_path"])
                return 0.8, {"A": "ru-RU-SvetlanaNeural", "B": "en-US-AndrewMultilingualNeural"}, True

            turns = [
                {"speaker": "A", "text": "В 2027 году откроют центр."},
                {"speaker": "B", "text": "Его построят в Минске."},
            ]
            with mock.patch.object(speech, "_synth_with_edge_dialogue", side_effect=fake_edge_dialogue), \
                 mock.patch.object(speech, "ensure_piper", side_effect=AssertionError("Piper must not be called")):
                res = speech.synthesize_dialogue(
                    turns,
                    engine="edge",
                    edge_voices={"A": "ru-RU-SvetlanaNeural", "B": "en-US-AndrewMultilingualNeural"},
                    edge_rate="+4%",
                    edge_pitch="-6Hz",
                    out_path=td / "d.wav",
                    work_dir=td / "work",
                    timeout=30.0,
                )
            self.assertEqual(captured["clean"], [("A", "В 2027 году откроют центр."), ("B", "Его построят в Минске.")])
            self.assertEqual(captured["explicit_voices"], {"A": "ru-RU-SvetlanaNeural", "B": "en-US-AndrewMultilingualNeural"})
            self.assertEqual(captured["rate"], "+4%")
            self.assertEqual(captured["pitch"], "-6Hz")
            self.assertEqual(res["voice"], "edge:ru-RU-SvetlanaNeural+edge:en-US-AndrewMultilingualNeural")
            self.assertEqual(res["engine"], "edge")
            self.assertTrue(res["fallbackUsed"])
            self.assertEqual(res["turns"], 2)

    def test_dialogue_auto_falls_back_to_silero_and_monologue_uses_single_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            spoken = []

            def fake_silero(*, speaker, lines, work_dir, out_path):
                spoken.append(speaker)
                _write_tone(out_path)
                return 0.3

            with mock.patch.object(speech, "_synth_with_edge_dialogue", side_effect=speech.SpeechError("edge недоступен")), \
                 mock.patch.object(speech, "_synth_with_silero", side_effect=fake_silero), \
                 mock.patch.object(speech, "ensure_piper", side_effect=AssertionError("Piper must not be called")):
                res = speech.synthesize_dialogue(
                    [{"speaker": "A", "text": "Первая реплика."}, {"speaker": "B", "text": "Вторая реплика."}],
                    engine="auto",
                    out_path=td / "d.wav",
                    work_dir=td / "work",
                )
            self.assertEqual(spoken, ["aidar", "baya"])
            self.assertEqual(res["engine"], "silero")
            self.assertTrue(res["fallbackUsed"])

            spoken.clear()
            with mock.patch.object(speech, "_synth_with_silero", side_effect=fake_silero):
                mono = speech.synthesize_dialogue(
                    [{"speaker": "A", "text": "Монолог одного ведущего."}],
                    engine="silero",
                    out_path=td / "m.wav",
                    work_dir=td / "work",
                )
            self.assertEqual(spoken, ["baya"])
            self.assertEqual(mono["voice"], "silero:baya")
            self.assertEqual(mono["engine"], "silero")


if __name__ == "__main__":
    unittest.main()
