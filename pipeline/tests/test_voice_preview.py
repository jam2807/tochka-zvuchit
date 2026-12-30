# -*- coding: utf-8 -*-
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import config, speech, voice_preview


def base_env(**overrides):
    env = {
        "PREVIEW_ID": "pv_1234abcd",
        "MODE": "single",
        "PAYLOAD": json.dumps({"text": "Белорусский музей получил в дар работы скульптора."}, ensure_ascii=False),
        "VOICE_A": "ru-RU-DmitryNeural",
        "VOICE_B": "",
        "RATE": "-4%",
        "PITCH": "-3Hz",
    }
    env.update(overrides)
    return env


class ParseRequestTests(unittest.TestCase):
    def test_single_defaults_and_overrides(self):
        req = voice_preview.parse_request(base_env())
        self.assertEqual(req["mode"], "single")
        self.assertEqual(req["voice_a"], "ru-RU-DmitryNeural")
        self.assertEqual(req["voice_b"], "en-US-AvaMultilingualNeural")
        self.assertEqual(req["rate"], "-4%")
        self.assertEqual(req["pitch"], "-3Hz")
        self.assertIn("музей", req["text"])

        req2 = voice_preview.parse_request(
            base_env(VOICE_A="ru-RU-SvetlanaNeural", VOICE_B="en-US-AndrewMultilingualNeural", RATE="0%", PITCH="+2")
        )
        self.assertEqual(req2["voice_a"], "ru-RU-SvetlanaNeural")
        self.assertEqual(req2["voice_b"], "en-US-AndrewMultilingualNeural")
        self.assertEqual(req2["rate"], "+0%")
        self.assertEqual(req2["pitch"], "+2Hz")

    def test_dialogue_requires_both_roles(self):
        payload = {"turns": [{"speaker": "A", "text": "Первая реплика."}, {"speaker": "B", "text": "Вторая реплика."}]}
        req = voice_preview.parse_request(base_env(MODE="dialogue", PAYLOAD=json.dumps(payload, ensure_ascii=False)))
        self.assertEqual(req["mode"], "dialogue")
        self.assertEqual(len(req["turns"]), 2)
        self.assertEqual(req["voice_b"], "en-US-AvaMultilingualNeural")

    def test_rejects_invalid_requests(self):
        bad = [
            base_env(PREVIEW_ID="bad_id"),
            base_env(PREVIEW_ID="pv_1234567"),  # меньше 8 символов после pv_
            base_env(MODE="choir"),
            base_env(VOICE_A="aidar"),
            base_env(VOICE_B="The Cut"),
            base_env(RATE="быстро"),
            base_env(PITCH="3%"),
            base_env(PAYLOAD=json.dumps({"text": "Ок"})),
            base_env(PAYLOAD=json.dumps({"text": "а" * 601}, ensure_ascii=False)),
            base_env(PAYLOAD="not json"),
            base_env(MODE="dialogue", PAYLOAD=json.dumps({"turns": [{"speaker": "A", "text": "Одна реплика."}]})),
            base_env(
                MODE="dialogue",
                PAYLOAD=json.dumps({"turns": [{"speaker": "A", "text": "Первая реплика."}, {"speaker": "A", "text": "Вторая реплика."}]}),
            ),
        ]
        for env in bad:
            with self.assertRaises(ValueError, msg=str(env)[:80]):
                voice_preview.parse_request(env)

    def test_rejects_too_long_total(self):
        turns = [{"speaker": "A" if i % 2 == 0 else "B", "text": "Длинная реплика " * 10} for i in range(4)]
        with self.assertRaises(ValueError):
            voice_preview.parse_request(base_env(MODE="dialogue", PAYLOAD=json.dumps({"turns": turns}, ensure_ascii=False)))


class RunTests(unittest.TestCase):
    def _fake_temp_wav(self, *args, **kwargs):
        out_path = kwargs["out_path"]
        Path(out_path).write_bytes(b"RIFF" + b"\x00" * 2000)
        return {
            "path": str(out_path),
            "voice": "edge:ru-RU-DmitryNeural",
            "engine": "edge",
            "fallbackUsed": False,
            "duration": 1.2,
            "lines": 1,
            "chars": 10,
        }

    def test_run_single_success_reports_done_audio(self):
        captured = {}

        def fake_report(payload):
            captured.update(payload)
            return {"ok": True}

        def fake_build_preview(voice_wav, out_m4a):
            Path(out_m4a).write_bytes(b"ftyp" + b"\x00" * 2000)
            return {"duration": 1.5}

        with tempfile.TemporaryDirectory() as tmp:
            env = base_env()
            env["TZ_CACHE_DIR"] = tmp
            with mock.patch.object(config, "pipeline_token", return_value="test-token"), \
                 mock.patch.object(voice_preview.speech, "synthesize", side_effect=self._fake_temp_wav) as synth, \
                 mock.patch.object(voice_preview.audio, "build_preview_audio", side_effect=fake_build_preview), \
                 mock.patch.object(voice_preview.api, "voice_preview_report", side_effect=fake_report):
                rc = voice_preview.run(env)
        self.assertEqual(rc, 0)
        self.assertEqual(synth.call_args.kwargs["engine"], "edge")
        self.assertFalse(synth.call_args.kwargs["allow_fallback"])
        self.assertEqual(synth.call_args.kwargs["edge_voice"], "ru-RU-DmitryNeural")
        self.assertEqual(captured["id"], "pv_1234abcd")
        self.assertEqual(captured["status"], "done")
        self.assertEqual(captured["engine"], "edge")
        self.assertEqual(captured["duration"], 1.5)
        raw = base64.b64decode(captured["audioBase64"].split(",", 1)[1])
        self.assertTrue(raw.startswith(b"ftyp"))

    def test_run_dialogue_passes_voices_and_error_reports(self):
        captured = {}

        def fake_dialogue(*args, **kwargs):
            captured["kwargs"] = kwargs
            Path(kwargs["out_path"]).write_bytes(b"RIFF" + b"\x00" * 2000)
            return {"voice": "edge:x+edge:y", "engine": "edge", "duration": 2.0}

        def fake_build_preview(voice_wav, out_m4a):
            Path(out_m4a).write_bytes(b"ftyp" + b"\x00" * 2000)
            return {"duration": 2.0}

        payload = {"turns": [{"speaker": "A", "text": "Первая реплика."}, {"speaker": "B", "text": "Вторая реплика."}]}
        env = base_env(
            MODE="dialogue",
            PAYLOAD=json.dumps(payload, ensure_ascii=False),
            VOICE_A="en-US-AndrewMultilingualNeural",
            VOICE_B="ru-RU-SvetlanaNeural",
        )
        reports = []
        with tempfile.TemporaryDirectory() as tmp:
            env["TZ_CACHE_DIR"] = tmp
            with mock.patch.object(config, "pipeline_token", return_value="test-token"), \
                 mock.patch.object(voice_preview.speech, "synthesize_dialogue", side_effect=fake_dialogue), \
                 mock.patch.object(voice_preview.audio, "build_preview_audio", side_effect=fake_build_preview), \
                 mock.patch.object(voice_preview.api, "voice_preview_report", side_effect=lambda p: reports.append(p) or {"ok": True}):
                rc = voice_preview.run(env)
        self.assertEqual(rc, 0)
        self.assertEqual(
            captured["kwargs"]["edge_voices"],
            {"A": "en-US-AndrewMultilingualNeural", "B": "ru-RU-SvetlanaNeural"},
        )
        self.assertFalse(captured["kwargs"]["allow_fallback"])
        self.assertEqual(reports[0]["status"], "done")

        # Ошибка синтеза → status=error в Worker, код возврата 1.
        reports.clear()
        with tempfile.TemporaryDirectory() as tmp:
            env2 = base_env()
            env2["TZ_CACHE_DIR"] = tmp
            with mock.patch.object(config, "pipeline_token", return_value="test-token"), \
                 mock.patch.object(voice_preview.speech, "synthesize", side_effect=speech.SpeechError("edge-tts не ответил")), \
                 mock.patch.object(voice_preview.api, "voice_preview_report", side_effect=lambda p: reports.append(p) or {"ok": True}):
                rc2 = voice_preview.run(env2)
        self.assertEqual(rc2, 1)
        self.assertEqual(reports[0]["status"], "error")
        self.assertIn("edge-tts не ответил", reports[0]["message"])
        self.assertNotIn("audioBase64", reports[0])

    def test_invalid_request_reports_error_when_id_is_valid(self):
        reports = []
        env = base_env(PAYLOAD=json.dumps({"text": "Ок"}))
        with mock.patch.object(config, "pipeline_token", return_value="test-token"), \
             mock.patch.object(voice_preview.api, "voice_preview_report", side_effect=lambda p: reports.append(p) or {"ok": True}):
            rc = voice_preview.run(env)
        self.assertEqual(rc, 2)
        self.assertEqual(reports[0]["status"], "error")
        self.assertIn("слишком короткий", reports[0]["message"])


if __name__ == "__main__":
    unittest.main()
