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

from pipeline import config, music


def jamendo_item(**over):
    item = {
        "id": 123456,
        "name": "Night Drive",
        "artist_name": "Test Artist",
        "album_name": "Test Album",
        "duration": 215,
        "audiodownload_allowed": True,
        "audiodownload": "https://prod-1.storage.jamendo.com/?trackid=123456&format=mp32",
        "shareurl": "https://www.jamendo.com/track/123456/night-drive",
        "license_ccurl": "http://creativecommons.org/licenses/by/3.0/",
        "musicinfo": {
            "vocalinstrumental": "instrumental",
            "speed": "medium",
            "tags": {"genres": ["electronic", "ambient"]},
        },
    }
    item.update(over)
    return item


class LicenseTests(unittest.TestCase):
    def test_accepts_cc0_and_cc_by_only(self):
        self.assertEqual(music.parse_license("http://creativecommons.org/licenses/by/3.0/"), ("CC BY 3.0", "https://creativecommons.org/licenses/by/3.0/"))
        self.assertEqual(music.parse_license("https://creativecommons.org/licenses/by/4.0/"), ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"))
        self.assertEqual(
            music.parse_license("http://creativecommons.org/publicdomain/zero/1.0/"),
            ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
        )
        for bad in (
            "http://creativecommons.org/licenses/by-sa/3.0/",
            "http://creativecommons.org/licenses/by-nc/3.0/",
            "http://creativecommons.org/licenses/by-nd/4.0/",
            "http://creativecommons.org/licenses/by-nc-sa/4.0/",
            "",
            "https://example.com/license",
            None,
        ):
            self.assertIsNone(music.parse_license(bad), bad)


class CandidateTests(unittest.TestCase):
    def test_valid_candidate_is_normalized(self):
        cand = music._candidate_from_jamendo(jamendo_item(), daypart="night", query_tag="ambient")
        self.assertIsNotNone(cand)
        self.assertEqual(cand["id"], "jm_123456")
        self.assertEqual(cand["artist"], "Test Artist")
        self.assertEqual(cand["title"], "Night Drive")
        self.assertEqual(cand["daypart"], "night")
        self.assertEqual(cand["license"], "CC BY 3.0")
        self.assertEqual(cand["licenseUrl"], "https://creativecommons.org/licenses/by/3.0/")
        self.assertEqual(cand["source"], "Jamendo")
        self.assertIn("jamendo.com/track/123456", cand["sourceUrl"])
        self.assertEqual(cand["genres"][:2], ["electronic", "ambient"])
        self.assertAlmostEqual(cand["energy"], 0.55)

    def test_rejects_bad_candidates(self):
        cases = [
            jamendo_item(audiodownload_allowed=False),
            jamendo_item(audiodownload=""),
            jamendo_item(license_ccurl="http://creativecommons.org/licenses/by-nc/3.0/"),
            jamendo_item(duration=30),
            jamendo_item(duration=900),
            jamendo_item(name="Podcast episode 1"),
            jamendo_item(artist_name=""),
            jamendo_item(id=""),
        ]
        for item in cases:
            self.assertIsNone(music._candidate_from_jamendo(item, daypart="day", query_tag="pop"))

    def test_cc0_and_html_entities(self):
        cand = music._candidate_from_jamendo(
            jamendo_item(name="Rock &amp; Roll", license_ccurl="http://creativecommons.org/publicdomain/zero/1.0/"),
            daypart="evening",
            query_tag="rock",
        )
        self.assertEqual(cand["title"], "Rock & Roll")
        self.assertEqual(cand["license"], "CC0 1.0")

    def test_licensed_track_filter(self):
        good = {
            "id": "jm_1",
            "file": "jm_1.m4a",
            "title": "T",
            "source": "Jamendo",
            "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
        }
        self.assertTrue(music._is_licensed_track(good))
        self.assertFalse(music._is_licensed_track({**good, "source": "ACE-Step 1.5"}))
        self.assertFalse(music._is_licensed_track({**good, "licenseUrl": ""}))
        self.assertFalse(music._is_licensed_track({**good, "licenseUrl": "https://creativecommons.org/licenses/by-nc/4.0/"}))
        self.assertFalse(music._is_licensed_track({**good, "id": ""}))


class SelectionTests(unittest.TestCase):
    def _cand(self, i, artist="A", day="day"):
        return {
            "id": f"jm_{i}",
            "jamendoId": str(i),
            "title": f"T{i}",
            "artist": artist,
            "daypart": day,
            "duration": 200.0,
            "genres": [],
        }

    def test_pick_next_balances_dayparts_and_caps_artist(self):
        queues = {
            "morning": [self._cand(1, "A", "morning"), self._cand(2, "A", "morning"), self._cand(3, "A", "morning")],
            "day": [self._cand(4, "B", "day"), self._cand(5, "C", "day")],
            "evening": [],
            "attention": [],
            "night": [],
        }
        counts = {"morning": 0, "day": 0}
        artists = {}
        first = music._pick_next(queues, daypart_counts=counts, artist_counts=artists, target_total=10, blocked_ids=set(), blocked_names=set())
        self.assertEqual(first["daypart"], "day")  # day share quota is bigger
        counts[first["daypart"]] += 1
        artists[first["artist"].lower()] = 1
        second = music._pick_next(queues, daypart_counts=counts, artist_counts=artists, target_total=10, blocked_ids={first["id"]}, blocked_names=set())
        self.assertIsNotNone(second)
        self.assertNotEqual(second["id"], first["id"])
        # A can appear only twice even if more of A are queued.
        artists["a"] = 2
        seen = []
        while True:
            c = music._pick_next(queues, daypart_counts={"morning": 0, "day": 10}, artist_counts=artists, target_total=10, blocked_ids=set(), blocked_names=set())
            if c is None:
                break
            seen.append(c["artist"])
            break
        self.assertNotEqual(seen, ["A"])


class ManifestAndIngestTests(unittest.TestCase):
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

    def test_ingest_adds_jamendo_tracks_and_removes_old_ai(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            mdir = td / "music"
            cache = td / "cache"
            mdir.mkdir()
            cache.mkdir()
            mpath = td / "manifest.json"
            legacy = {
                "id": "ace_old",
                "title": "AI track",
                "file": "ace_old.m4a",
                "duration": 150,
                "daypart": "day",
                "source": "ACE-Step 1.5",
                "license": "AI-generated (ACE-Step 1.5, MIT)",
            }
            mpath.write_text(json.dumps({"version": 1, "updatedAt": None, "tracks": [legacy]}), encoding="utf-8")

            queues = {
                "morning": [music._candidate_from_jamendo(jamendo_item(id=11, name="Morning Song"), daypart="morning", query_tag="pop")],
                "day": [music._candidate_from_jamendo(jamendo_item(id=22, name="Day Song"), daypart="day", query_tag="electronic")],
                "evening": [],
                "attention": [],
                "night": [],
            }

            def fake_download(cand, *, raw_dir):
                raw = raw_dir / f"{cand['id']}.mp3"
                raw.parent.mkdir(parents=True, exist_ok=True)
                raw.write_bytes(b"fake")
                return raw

            def fake_transcode(src, out, **kwargs):
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"\x00\x00\x00\x18ftypM4A " + b"x" * 1000)
                return {"duration": 210.0}

            def fake_qa(path, **kwargs):
                return {"duration": 210.5, "lufs": -16.1}

            env = {"JAMENDO_CLIENT_ID": "test-client"}
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(music.config, "MUSIC_DIR", mdir), \
                 mock.patch.object(music.config, "cache_dir", lambda: cache), \
                 mock.patch.object(music, "discover_candidates", return_value=queues), \
                 mock.patch.object(music, "_download_candidate", side_effect=fake_download), \
                 mock.patch.object(music.audio, "transcode_music", side_effect=fake_transcode), \
                 mock.patch.object(music.audio, "qa_music", side_effect=fake_qa), \
                 mock.patch.object(music.api, "report", return_value=True):
                rc = music.main(["ingest", "--limit", "2", "--target", "250", "--manifest", str(mpath)])
            self.assertEqual(rc, 0)
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["tracks"]), 2)
            ids = {t["id"] for t in manifest["tracks"]}
            self.assertEqual(ids, {"jm_11", "jm_22"})
            self.assertNotIn("ace_old", ids)
            for t in manifest["tracks"]:
                self.assertEqual(t["source"], "Jamendo")
                self.assertEqual(t["license"], "CC BY 3.0")
                self.assertTrue(t["licenseUrl"].startswith("https://creativecommons.org/licenses/by/3.0/"))
                self.assertTrue(t["sourceUrl"].startswith("https://www.jamendo.com/track/"))
                self.assertEqual(t["artist"], "Test Artist")
                self.assertEqual(t["duration"], 210.5)
            self.assertTrue((mdir / "jm_11.m4a").is_file())

    def test_ingest_without_client_id_returns_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text('{"version":1,"updatedAt":null,"tracks":[]}', encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "JAMENDO_CLIENT_ID"}
            with mock.patch.dict(os.environ, env, clear=True):
                rc = music.main(["ingest", "--dry-run", "--manifest", str(mpath)])
            self.assertEqual(rc, 2)


class PublishTests(unittest.TestCase):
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
                 mock.patch.object(music.api, "music_check", return_value={"ok": True, "tracks": []}), \
                 mock.patch.object(music.api, "music_upload", side_effect=fake_upload), \
                 mock.patch.object(music.api, "music", side_effect=fake_music), \
                 mock.patch.object(music.api, "report", side_effect=fake_report):
                rc = music.main(["publish", "--manifest", str(mpath)])
            self.assertEqual(rc, 0)
            self.assertEqual(calls["uploads"], [("t1", "t1.m4a", 150.0, data)])
            self.assertEqual(calls["music"][0]["tracks"], manifest["tracks"])
            self.assertIn("манифест опубликован", calls["report"][0].lower())

    def test_publish_skips_audio_already_in_kv(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "music"
            mdir.mkdir()
            data = b"\x00\x00\x00\x18ftypM4A " + b"y" * 60000
            (mdir / "t1.m4a").write_bytes(data)
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(json.dumps({"version": 1, "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150.0}]}), encoding="utf-8")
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
            mpath.write_text(json.dumps({"version": 1, "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150}]}), encoding="utf-8")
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
            mpath.write_text(json.dumps({"version": 1, "tracks": [{"id": "t1", "file": "t1.m4a", "duration": 150}]}), encoding="utf-8")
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
