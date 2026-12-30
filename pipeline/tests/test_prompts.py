# -*- coding: utf-8 -*-
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import config, prompts


class ProfilesTests(unittest.TestCase):
    def test_five_dayparts_match_worker(self):
        self.assertEqual(tuple(prompts.DAYPART_ORDER), tuple(config.DAYPART_ORDER))
        self.assertEqual(set(prompts.PROFILES), set(config.DAYPART_ORDER))
        for name, profile in prompts.PROFILES.items():
            self.assertTrue(profile.subtitle)
            self.assertGreaterEqual(len(profile.titles), 8, name)
            self.assertGreaterEqual(len(profile.styles), 3, name)
            self.assertTrue(profile.genres, name)
            self.assertLess(profile.bpm_low, profile.bpm_high)
            self.assertLess(profile.energy_low, profile.energy_high)
            # Диапазоны BPM согласованы с config.DAYPARTS (допускаем небольшой запас).
            lo, hi = config.DAYPARTS[name]["bpm"]
            self.assertGreaterEqual(profile.bpm_low, lo - 5, name)
            self.assertLessEqual(profile.bpm_high, hi + 5, name)

    def test_prompts_are_instrumental_and_english(self):
        for name in prompts.DAYPART_ORDER:
            for variant in range(3):
                spec = prompts.make_track_spec(name, day_iso="2026-12-30", variant=variant, salt="s")
                prompt = spec["prompt"]
                self.assertIn("instrumental only", prompt)
                self.assertIn("no vocals", prompt)
                self.assertIn("no lyrics", prompt)
                self.assertIn(f"{spec['bpm']} BPM", prompt)
                self.assertIn(f"key of {spec['key']}", prompt)
                # Промпт для ACE-Step — латиница (кириллица в названиях не попадает).
                self.assertNotRegex(prompt, r"[А-Яа-яЁё]")
                self.assertTrue(prompt.startswith(("Upbeat", "Bright", "Fresh", "Light", "Smooth", "Refined", "Clean", "Laid-back", "Driving", "Energetic", "Neon", "Uplifting", "Calm", "Minimal", "Atmospheric", "Gentle", "Dreamy", "Mellow", "Slow")))
                self.assertIn(name, ("morning", "day", "evening", "attention", "night"))


class SpecTests(unittest.TestCase):
    def test_spec_is_deterministic(self):
        a = prompts.make_track_spec("evening", day_iso="2026-12-30", variant=0, salt="x")
        b = prompts.make_track_spec("evening", day_iso="2026-12-30", variant=0, salt="x")
        c = prompts.make_track_spec("evening", day_iso="2026-12-30", variant=1, salt="x")
        self.assertEqual(a, b)
        self.assertNotEqual(a["id"], c["id"])
        self.assertRegex(a["id"], r"^ace_evening_20261230_[0-9a-f]{6}$")
        self.assertEqual(a["daypart"], "evening")
        self.assertEqual(a["duration"], 150)
        self.assertTrue(a["title"])
        self.assertTrue(a["seed"] > 0)
        self.assertIn(a["key"], prompts.KEYS)

    def test_bpm_and_energy_within_profile(self):
        for name in prompts.DAYPART_ORDER:
            profile = prompts.PROFILES[name]
            for variant in range(10):
                spec = prompts.make_track_spec(name, day_iso="2026-12-01", variant=variant, salt=f"s{variant}")
                self.assertGreaterEqual(spec["bpm"], profile.bpm_low)
                self.assertLessEqual(spec["bpm"], profile.bpm_high)
                self.assertGreaterEqual(spec["energy"], profile.energy_low)
                self.assertLessEqual(spec["energy"], profile.energy_high)

    def test_invalid_duration_and_daypart(self):
        with self.assertRaises(ValueError):
            prompts.make_track_spec("unknown", day_iso="2026-12-30")
        with self.assertRaises(ValueError):
            prompts.make_track_spec("night", day_iso="2026-12-30", duration=11)
        with self.assertRaises(ValueError):
            prompts.make_track_spec("night", day_iso="2026-12-30", duration=900)


class PlanTests(unittest.TestCase):
    def test_default_rotation_is_one_track_per_day(self):
        seen = set()
        for day in ("2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"):
            plan = prompts.plan_tracks(day_iso=day)
            self.assertEqual(len(plan), 1)
            self.assertEqual(plan[0]["daypart"], prompts.default_daypart(day))
            seen.add(plan[0]["daypart"])
        self.assertEqual(seen, set(prompts.DAYPART_ORDER))

    def test_auto_bootstrap_makes_two_per_daypart(self):
        plan = prompts.plan_tracks(day_iso="2026-12-30", auto_bootstrap=True, existing_real_tracks=0)
        self.assertEqual(len(plan), 10)
        counts = {}
        for spec in plan:
            counts[spec["daypart"]] = counts.get(spec["daypart"], 0) + 1
        self.assertEqual(counts, {name: 2 for name in prompts.DAYPART_ORDER})
        # При достаточной библиотеке bootstrap не срабатывает.
        single = prompts.plan_tracks(day_iso="2026-12-30", auto_bootstrap=True, existing_real_tracks=5)
        self.assertEqual(len(single), 1)
        self.assertEqual(single[0]["daypart"], prompts.default_daypart("2026-12-30"))

    def test_explicit_count_and_dayparts(self):
        plan = prompts.plan_tracks(day_iso="2026-12-30", count=3, dayparts="night,attention", duration=90)
        self.assertEqual([s["daypart"] for s in plan], ["night", "attention", "night"])
        self.assertTrue(all(s["duration"] == 90 for s in plan))
        self.assertEqual([s["variant"] for s in plan], [0, 0, 1])
        self.assertEqual(len({s["id"] for s in plan}), 3)

    def test_count_without_dayparts_rotates_from_today(self):
        day = "2026-12-30"
        today = prompts.default_daypart(day)
        plan = prompts.plan_tracks(day_iso=day, count=5)
        self.assertEqual(len(plan), 5)
        self.assertEqual(plan[0]["daypart"], today)
        self.assertEqual(set(s["daypart"] for s in plan), set(prompts.DAYPART_ORDER))

    def test_validation(self):
        with self.assertRaises(ValueError):
            prompts.plan_tracks(day_iso="2026-12-30", count=0)
        with self.assertRaises(ValueError):
            prompts.plan_tracks(day_iso="2026-12-30", count=31)
        with self.assertRaises(ValueError):
            prompts.plan_tracks(day_iso="2026-12-30", duration=10)
        with self.assertRaises(ValueError):
            prompts.plan_tracks(day_iso="2026-12-30", dayparts="morning,unknown")
        self.assertEqual(len(prompts.expand_dayparts("all", "2026-12-30")), 5)


if __name__ == "__main__":
    unittest.main()
