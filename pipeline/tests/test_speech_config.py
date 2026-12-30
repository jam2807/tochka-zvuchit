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

            with mock.patch.object(speech, "_synth_with_silero", side_effect=speech.SpeechError("silero сломан")), \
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
            with mock.patch.object(speech, "_synth_with_silero", side_effect=speech.SpeechError("нет Silero")), \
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


if __name__ == "__main__":
    unittest.main()
