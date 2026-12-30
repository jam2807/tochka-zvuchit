# -*- coding: utf-8 -*-
import array
import math
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import audio, config

HAS_FFMPEG = bool(shutil.which(config.ffmpeg_bin()) and shutil.which(config.ffprobe_bin()))


def _write_tone(path: Path, *, seconds: float, rate: int, channels: int, freq: float, amp: float = 0.25) -> None:
    frames = int(seconds * rate)
    samples = array.array("h")
    for i in range(frames):
        # Две слегка расстроенные частоты по каналам, чтобы стерео не было моно.
        v1 = amp * math.sin(2 * math.pi * freq * i / rate)
        if channels == 1:
            samples.append(int(max(-1.0, min(1.0, v1)) * 32767))
        else:
            v2 = amp * math.sin(2 * math.pi * (freq * 1.01) * i / rate)
            samples.append(int(max(-1.0, min(1.0, v1)) * 32767))
            samples.append(int(max(-1.0, min(1.0, v2)) * 32767))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg/ffprobe не установлены")
class AudioTests(unittest.TestCase):
    def test_has_ftyp(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "x.bin"
            f.write_bytes(b"\x00\x00\x00\x18ftypM4A ")
            self.assertTrue(audio.has_ftyp(f))
            f.write_bytes(b"\x00\x00\x00\x18junk")
            self.assertFalse(audio.has_ftyp(f))
            self.assertFalse(audio.has_ftyp(Path(tmp) / "missing"))

    def test_capsule_build_and_qa(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            voice = td / "voice.wav"
            _write_tone(voice, seconds=1.2, rate=22050, channels=1, freq=180.0, amp=0.3)
            out = td / "capsule.m4a"
            info = audio.build_capsule_audio(voice, out)
            self.assertTrue(audio.has_ftyp(out))
            self.assertEqual(info["codec"], "aac")
            self.assertEqual(info["channels"], 1)
            self.assertEqual(info["sample_rate"], 48000)
            self.assertGreaterEqual(info["duration"], 10.15)
            self.assertLessEqual(info["duration"], 10.5)
            qa = audio.qa_capsule(out)
            self.assertGreaterEqual(qa["duration"], 10.0)
            self.assertGreater(qa["mean_volume"], -42.0)
            self.assertLess(qa["max_volume"], 0.6)

    def test_capsule_without_bed(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            voice = td / "voice.wav"
            _write_tone(voice, seconds=0.8, rate=22050, channels=1, freq=200.0, amp=0.3)
            out = td / "capsule_nobed.m4a"
            info = audio.build_capsule_audio(voice, out, bed_path=td / "missing-bed.m4a")
            self.assertEqual(info["channels"], 1)
            self.assertGreaterEqual(info["duration"], 10.15)
            qa = audio.qa_capsule(out)
            self.assertGreater(qa["max_volume"], -20.0)

    def test_capsule_qa_rejects_non_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.m4a"
            bad.write_bytes(b"not audio at all" * 1000)
            with self.assertRaises(audio.AudioError):
                audio.qa_capsule(bad)

    def test_build_capsule_missing_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(audio.AudioError):
                audio.build_capsule_audio(Path(tmp) / "nope.wav", Path(tmp) / "out.m4a")

    def test_music_transcode_and_qa(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            src = td / "raw.wav"
            _write_tone(src, seconds=5.0, rate=48000, channels=2, freq=330.0, amp=0.2)
            out = td / "track.m4a"
            info = audio.transcode_music(src, out)
            self.assertTrue(audio.has_ftyp(out))
            self.assertEqual(info["codec"], "aac")
            self.assertEqual(info["channels"], 2)
            self.assertEqual(info["sample_rate"], 48000)
            self.assertAlmostEqual(info["duration"], 5.0, delta=0.35)
            qa = audio.qa_music(out, min_duration=3.0, max_duration=30.0)
            self.assertAlmostEqual(qa["lufs"], -16.0, delta=3.5)
            self.assertLessEqual(qa["true_peak"], -0.05)

    def test_probe_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(audio.AudioError):
                audio.probe(Path(tmp) / "missing.m4a")

    def test_demo_assets_are_valid(self):
        manifest = config.MANIFEST_PATH
        self.assertTrue(manifest.is_file())
        loop = config.FALLBACK_DIR / "loop.m4a"
        launch = config.FALLBACK_DIR / "launch.m4a"
        for f in (loop, launch):
            self.assertTrue(f.is_file(), f)
            self.assertTrue(audio.has_ftyp(f), f)
        self.assertAlmostEqual(audio.probe(loop)["duration"], 20.0, delta=0.3)
        self.assertAlmostEqual(audio.probe(launch)["duration"], 4.6, delta=0.3)


if __name__ == "__main__":
    unittest.main()
