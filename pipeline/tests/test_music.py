# -*- coding: utf-8 -*-
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import config, music, prompts


class PayloadTests(unittest.TestCase):
    def test_template_is_49_args(self):
        template = json.loads(config.ACESTEP_TEMPLATE_PATH.read_text(encoding="utf-8"))
        self.assertIsInstance(template, list)
        self.assertEqual(len(template), 49)

    def test_build_payload_overrides_generation_fields(self):
        template = json.loads(config.ACESTEP_TEMPLATE_PATH.read_text(encoding="utf-8"))
        before = json.dumps(template, ensure_ascii=False)
        spec = prompts.make_track_spec(
            "morning", day_iso="2026-12-30", variant=0, salt="s", duration=120
        )
        payload = music.build_acestep_payload(spec)
        self.assertEqual(len(payload), 49)
        self.assertEqual(payload[0], "acestep-v15-turbo")
        self.assertEqual(payload[1], "custom")
        self.assertEqual(payload[2], "")
        self.assertEqual(payload[4], spec["prompt"])
        self.assertEqual(payload[5], "[Instrumental]")
        self.assertEqual(payload[6], spec["bpm"])
        self.assertEqual(payload[7], spec["key"])
        self.assertEqual(payload[8], "4")
        self.assertEqual(payload[10], 8)
        self.assertEqual(payload[11], 7)
        self.assertIs(payload[12], True)
        self.assertEqual(payload[13], "-1")
        self.assertEqual(payload[15], 120)
        self.assertEqual(payload[16], 1)
        self.assertEqual(payload[30], "flac")
        # Исходный шаблон не мутирован.
        self.assertEqual(json.dumps(template, ensure_ascii=False), before)

    def test_find_audio_in_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            flac = Path(tmp) / "song.flac"
            flac.write_bytes(b"fLaC" + b"\x00" * 100)
            result = [
                {"__type__": "update"},
                {"__type__": "update"},
                [str(flac), str(Path(tmp) / "song.json")],
                "Generation Complete",
                "",
            ]
            self.assertEqual(music._find_audio_in_result(result), str(flac))
            self.assertEqual(music._find_audio_in_result({"audio": {"path": str(flac)}}), str(flac))
            self.assertEqual(
                music._find_audio_in_result(["https://example.pages.dev/media/music/x.m4a?download=1"]),
                "https://example.pages.dev/media/music/x.m4a?download=1",
            )
            self.assertIsNone(music._find_audio_in_result([{"__type__": "update"}, "Done!", "https://example.com/"]))
            self.assertEqual(
                music._find_audio_in_result("https://example.com/song.m4a"),
                "https://example.com/song.m4a",
            )
            self.assertIsNone(music._find_audio_in_result("https://example.com/page"))

    def test_manifest_load_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "manifest.json"
            empty = music.load_manifest(p)
            self.assertEqual(empty["tracks"], [])
            manifest = {"version": 1, "updatedAt": "2026-12-30T00:00:00Z", "tracks": [{"id": "t1"}]}
            music.save_manifest(manifest, p)
            loaded = music.load_manifest(p)
            self.assertEqual(loaded["tracks"], [{"id": "t1"}])
            p.write_text("{not json", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                music.load_manifest(p)
            p.write_text('{"tracks": "nope"}', encoding="utf-8")
            with self.assertRaises(RuntimeError):
                music.load_manifest(p)


class CliTests(unittest.TestCase):
    def test_generate_dry_run_does_not_touch_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text('{"version":1,"updatedAt":null,"tracks":[]}', encoding="utf-8")
            before = mpath.read_text(encoding="utf-8")
            rc = music.main(
                [
                    "generate", "--dry-run", "--date", "2026-12-30", "--dayparts", "morning",
                    "--count", "1", "--salt", "test", "--manifest", str(mpath),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(mpath.read_text(encoding="utf-8"), before)

    def test_generate_invalid_args_returns_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            rc = music.main(["generate", "--dry-run", "--dayparts", "unknown", "--manifest", str(mpath)])
            self.assertEqual(rc, 2)
            rc2 = music.main(["generate", "--dry-run", "--count", "0", "--manifest", str(mpath)])
            self.assertEqual(rc2, 2)

    def test_publish_uploads_missing_audio_then_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "music"
            mdir.mkdir()
            data = b"\x00\x00\x00\x18ftypM4A " + b"x" * 60000
            (mdir / "t1.m4a").write_bytes(data)
            mpath = Path(tmp) / "manifest.json"
            manifest = {
                "version": 1,
                "updatedAt": "2026-12-30T00:00:00Z",
                "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150.0, "title": "Тест"}],
            }
            mpath.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            calls = {"uploads": [], "music": []}

            def fake_check():
                calls["check"] = True
                return {"ok": True, "tracks": []}

            def fake_upload(tid, fname, duration, b64):
                calls["uploads"].append((tid, fname, duration, base64.b64decode(b64)))
                return {"ok": True, "bytes": len(data)}

            def fake_music(payload):
                calls["music"].append(payload)
                return {
                    "ok": True,
                    "manifest": {"trackCount": 1, "totalMin": 2.5, "byDaypart": {"morning": 1}},
                    "rebuild": {"built": 6, "musicTracks": 1},
                }

            def fake_report(message, **kwargs):
                calls["report"] = (message, kwargs)
                return True

            with mock.patch.object(music.config, "MUSIC_DIR", mdir), \
                 mock.patch.object(music.api, "music_check", side_effect=fake_check), \
                 mock.patch.object(music.api, "music_upload", side_effect=fake_upload), \
                 mock.patch.object(music.api, "music", side_effect=fake_music), \
                 mock.patch.object(music.api, "report", side_effect=fake_report):
                rc = music.main(["publish", "--manifest", str(mpath)])
            self.assertEqual(rc, 0)
            self.assertTrue(calls.get("check"))
            self.assertEqual(calls["uploads"], [("t1", "t1.m4a", 150.0, data)])
            self.assertEqual(calls["music"], [manifest])
            self.assertIn("манифест опубликован", calls["report"][0].lower())
            self.assertEqual(calls["report"][1]["source"], "music")

    def test_publish_skips_audio_already_in_kv(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "music"
            mdir.mkdir()
            data = b"\x00\x00\x00\x18ftypM4A " + b"y" * 60000
            (mdir / "t1.m4a").write_bytes(data)
            mpath = Path(tmp) / "manifest.json"
            manifest = {
                "version": 1,
                "updatedAt": "2026-12-30T00:00:00Z",
                "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150.0}],
            }
            mpath.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(music.config, "MUSIC_DIR", mdir), \
                 mock.patch.object(music.api, "music_check", return_value={"ok": True, "tracks": [{"id": "t1", "size": len(data)}]}), \
                 mock.patch.object(music.api, "music_upload", side_effect=AssertionError("upload must not be called")), \
                 mock.patch.object(music.api, "music", return_value={"ok": True, "manifest": {"trackCount": 1}, "rebuild": {}}) as fake_music, \
                 mock.patch.object(music.api, "report", return_value=True):
                rc = music.main(["publish", "--manifest", str(mpath)])
            self.assertEqual(rc, 0)
            self.assertEqual(fake_music.call_count, 1)

    def test_publish_aborts_when_audio_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "music"
            mdir.mkdir()
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(
                json.dumps({"version": 1, "updatedAt": "2026-12-30T00:00:00Z", "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150}]}),
                encoding="utf-8",
            )
            with mock.patch.object(music.config, "MUSIC_DIR", mdir), \
                 mock.patch.object(music.api, "music_check", return_value={"ok": True, "tracks": []}), \
                 mock.patch.object(music.api, "music", side_effect=AssertionError("manifest must not be published")):
                rc = music.main(["publish", "--manifest", str(mpath)])
            self.assertEqual(rc, 1)

    def test_publish_aborts_when_upload_response_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "music"
            mdir.mkdir()
            (mdir / "t1.m4a").write_bytes(b"\x00\x00\x00\x18ftypM4A " + b"z" * 60000)
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(
                json.dumps({"version": 1, "updatedAt": "2026-12-30T00:00:00Z", "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150}]}),
                encoding="utf-8",
            )
            with mock.patch.object(music.config, "MUSIC_DIR", mdir), \
                 mock.patch.object(music.api, "music_check", return_value={"ok": True, "tracks": []}), \
                 mock.patch.object(music.api, "music_upload", return_value={"ok": True, "bytes": 1}), \
                 mock.patch.object(music.api, "music", side_effect=AssertionError("manifest must not be published")):
                rc = music.main(["publish", "--manifest", str(mpath)])
            self.assertEqual(rc, 1)

    def test_publish_empty_manifest_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text('{"version":1,"updatedAt":null,"tracks":[]}', encoding="utf-8")
            rc = music.main(["publish", "--skip-upload", "--manifest", str(mpath)])
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
