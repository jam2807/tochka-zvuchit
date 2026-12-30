# -*- coding: utf-8 -*-
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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


class _AssetHandler(BaseHTTPRequestHandler):
    manifest = b"{}"
    file_bytes = b""
    file_name = "track.m4a"

    def log_message(self, *args):
        return

    def _send(self, status, body=b"", headers=None):
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/music/manifest.json":
            self._send(200, self.manifest, {"Content-Type": "application/json", "Content-Length": len(self.manifest)})
        elif path == f"/media/music/{self.file_name}":
            self._send(200, self.file_bytes, {"Content-Type": "audio/mp4", "Content-Length": len(self.file_bytes)})
        else:
            self._send(404, b"not found")

    def do_HEAD(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == f"/media/music/{self.file_name}":
            self._send(200, b"", {"Content-Length": len(self.file_bytes)})
        else:
            self._send(404, b"", {"Content-Length": 0})


class LiveCheckTests(unittest.TestCase):
    def _serve(self):
        manifest = {
            "version": 1,
            "updatedAt": "2026-12-30T00:00:00Z",
            "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150.0}],
        }
        _AssetHandler.manifest = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        _AssetHandler.file_bytes = b"\x00\x00\x00\x18ftypM4A " + b"x" * 20000
        _AssetHandler.file_name = "t1.m4a"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _AssetHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, manifest, f"http://127.0.0.1:{srv.server_address[1]}"

    def test_manifest_is_live(self):
        srv, manifest, base = self._serve()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                mdir = Path(tmp)
                (mdir / "t1.m4a").write_bytes(_AssetHandler.file_bytes)
                ok, reason = music._manifest_is_live(base, manifest, mdir, "stamp1")
                self.assertTrue(ok, reason)
                # Локальный манифест новее, чем на Pages.
                newer = dict(manifest, updatedAt="2026-12-31T00:00:00Z")
                ok2, reason2 = music._manifest_is_live(base, newer, mdir, "stamp1")
                self.assertFalse(ok2)
                self.assertIn("updatedAt", reason2)
                # Локального файла нет.
                (mdir / "t1.m4a").unlink()
                ok3, reason3 = music._manifest_is_live(base, manifest, mdir, "stamp1")
                self.assertFalse(ok3)
                self.assertIn("локально нет файла", reason3)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_manifest_not_found(self):
        srv, manifest, base = self._serve()
        try:
            # Подменяем имя файла, чтобы получить 404 на Pages.
            broken = {
                "version": 1,
                "updatedAt": manifest["updatedAt"],
                "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150.0}],
            }
            with tempfile.TemporaryDirectory() as tmp:
                mdir = Path(tmp)
                (mdir / "t1.m4a").write_bytes(_AssetHandler.file_bytes)
                ok, reason = music._manifest_is_live(base + "/nope", broken, mdir, "s")
                self.assertFalse(ok)
        finally:
            srv.shutdown()
            srv.server_close()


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

    def test_publish_calls_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            manifest = {
                "version": 1,
                "updatedAt": "2026-12-30T00:00:00Z",
                "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150.0, "title": "Тест"}],
            }
            mpath.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            calls = {}

            def fake_music(payload):
                calls["music"] = payload
                return {
                    "ok": True,
                    "manifest": {"trackCount": 1, "totalMin": 2.5, "byDaypart": {"morning": 1}},
                    "rebuild": {"built": 6, "musicTracks": 1},
                }

            def fake_report(message, **kwargs):
                calls["report"] = (message, kwargs)
                return True

            with mock.patch.object(music.api, "music", side_effect=fake_music), \
                 mock.patch.object(music.api, "report", side_effect=fake_report):
                rc = music.main(["publish", "--skip-live-check", "--manifest", str(mpath)])
            self.assertEqual(rc, 0)
            self.assertEqual(calls["music"], manifest)
            self.assertIn("манифест опубликован", calls["report"][0].lower())
            self.assertEqual(calls["report"][1]["source"], "music")

    def test_publish_empty_manifest_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text('{"version":1,"updatedAt":null,"tracks":[]}', encoding="utf-8")
            rc = music.main(["publish", "--skip-live-check", "--manifest", str(mpath)])
            self.assertEqual(rc, 1)

    def test_publish_aborts_when_not_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(
                json.dumps({"version": 1, "updatedAt": "2026-12-30T00:00:00Z", "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150}]}),
                encoding="utf-8",
            )
            with mock.patch.object(music, "_manifest_is_live", return_value=(False, "нет файла")):
                rc = music.main(["publish", "--manifest", str(mpath)])
            self.assertEqual(rc, 1)

    def test_wait_times_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(
                json.dumps({"version": 1, "updatedAt": "2026-12-30T00:00:00Z", "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150}]}),
                encoding="utf-8",
            )
            with mock.patch.object(music, "_manifest_is_live", return_value=(False, "ещё нет")), \
                 mock.patch.object(music.time, "sleep"), \
                 mock.patch.object(music.time, "monotonic", side_effect=[0.0, 0.0, 11.0]):
                rc = music.main(["wait", "--timeout", "10", "--interval", "2", "--manifest", str(mpath)])
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
