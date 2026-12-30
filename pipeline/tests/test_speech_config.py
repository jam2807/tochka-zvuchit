# -*- coding: utf-8 -*-
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import speech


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
                    out_path=td / "out.wav",
                    work_dir=td / "work",
                    piper_bin=str(exe),
                )
            self.assertEqual(calls, ["dmitri"])
            self.assertEqual(result["voice"], "dmitri")
            self.assertFalse(result["fallbackUsed"])


if __name__ == "__main__":
    unittest.main()
