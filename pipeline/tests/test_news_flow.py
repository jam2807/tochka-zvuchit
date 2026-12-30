# -*- coding: utf-8 -*-
import argparse
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import audio, capsules, config, editorial, llm, news, newstext, speech
from pipeline.editorial import Article

NOW = 1_800_000_000


def make_art(i: int, rubric: str) -> Article:
    slug = f"story-{i}"
    link = f"https://tochka.by/articles/{rubric}/{slug}/"
    title = f"Заголовок новости номер {i} — кто ответит на вопрос"
    lead = f"Первое полное предложение новости номер {i}. Второе предложение с подробностями новости номер {i}."
    return Article(
        guid=link,
        title=title,
        link=link,
        lead=lead,
        category=editorial.rubric_label(rubric),
        rubric=rubric,
        published_at=NOW - i * 60,
        sentences=editorial.complete_sentences(lead),
    )


class NewsFlowTests(unittest.TestCase):
    def _args(self, no_llm: bool) -> argparse.Namespace:
        return argparse.Namespace(
            dry_run=False,
            force=True,
            cap=6,
            mains=2,
            extended=0,
            digests=2,
            hours=36.0,
            rss_url=None,
            no_llm=no_llm,
        )

    def _run(self, no_llm: bool, *, llm_side_effect=None):
        articles = [
            make_art(1, "economics"),
            make_art(2, "technology"),
            make_art(3, "drive"),
            make_art(4, "life"),
            make_art(5, "sport"),
            make_art(6, "turizm"),
        ]
        materials = {
            a.link: (
                a.lead,
                f"{a.lead} Дополнительный контекст статьи номер {a.published_at}.",
            )
            for a in articles
        }
        captured = {"dialogue": [], "single": [], "payloads": [], "reports": []}

        def fake_fetch_material(link, **kwargs):
            return materials.get(link, ("", ""))

        def fake_synth_dialogue(turns, **kwargs):
            captured["dialogue"].append({"turns": turns, **kwargs})
            Path(kwargs["out_path"]).write_bytes(b"RIFF" + b"\x00" * 100)
            return {
                "path": str(kwargs["out_path"]),
                "voice": "edge:ru-RU-DmitryNeural+edge:en-US-AvaMultilingualNeural",
                "engine": "edge",
                "fallbackUsed": False,
                "duration": 24.0,
                "turns": len(turns),
            }

        def fake_synth(text, **kwargs):
            captured["single"].append({"text": text, **kwargs})
            Path(kwargs["out_path"]).write_bytes(b"RIFF" + b"\x00" * 100)
            return {
                "path": str(kwargs["out_path"]),
                "voice": "edge:ru-RU-DmitryNeural",
                "engine": "edge",
                "fallbackUsed": False,
                "duration": 38.0,
            }

        def fake_build_audio(voice_wav, m4a, **kwargs):
            Path(m4a).write_bytes(b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 2000)
            return {"duration": 24.0}

        def fake_ingest(payloads):
            captured["payloads"].extend(payloads)
            return {"ok": True, "stored": [{"id": p["id"], "kind": p["kind"]} for p in payloads]}

        def fake_report(message, **kwargs):
            captured["reports"].append({"message": message, **kwargs})
            return True

        def fake_llm(system, user, **kwargs):
            if llm_side_effect is not None:
                raise llm_side_effect
            raise AssertionError("LLM не должен вызываться при --no-llm")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(config, "cache_dir", return_value=Path(tmp)), \
                 mock.patch.object(config, "now_epoch", return_value=NOW), \
                 mock.patch.object(news, "fetch_articles", return_value=(articles, "test-rss", [])), \
                 mock.patch.object(editorial, "filter_eligible", return_value=(articles, [])), \
                 mock.patch.object(editorial, "select_digest_variants", return_value=[articles[0:3], articles[3:6]]), \
                 mock.patch.object(editorial, "fetch_article_material", side_effect=fake_fetch_material), \
                 mock.patch.object(news.api, "check", return_value={"ok": True, "new": [a.guid for a in articles], "recent": []}), \
                 mock.patch.object(news.api, "ingest", side_effect=fake_ingest), \
                 mock.patch.object(news.api, "rebuild", return_value={"ok": True, "rebuild": {"built": 10, "capsulesAvailable": 4, "musicTracks": 243}}), \
                 mock.patch.object(news.api, "report", side_effect=fake_report), \
                 mock.patch.object(newstext.llm, "complete", side_effect=fake_llm), \
                 mock.patch.object(speech, "synthesize_dialogue", side_effect=fake_synth_dialogue), \
                 mock.patch.object(speech, "synthesize", side_effect=fake_synth), \
                 mock.patch.object(audio, "build_capsule_audio", side_effect=fake_build_audio), \
                 mock.patch.object(audio, "qa_capsule", return_value={"duration": 24.0}):
                rc = news.run(self._args(no_llm))
        return rc, captured

    def test_run_without_llm_builds_dialogues_and_digests(self):
        rc, captured = self._run(no_llm=True)
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured["dialogue"]), 2)
        self.assertEqual(len(captured["single"]), 2)
        self.assertEqual(len(captured["payloads"]), 4)

        # Главные темы: диалог A/B с чередованием и отдельной финальной репликой-концовкой.
        for call in captured["dialogue"]:
            turns = call["turns"]
            self.assertGreaterEqual(len(turns), 3)
            speakers = [t["speaker"] for t in turns]
            self.assertEqual(speakers, ["A" if i % 2 == 0 else "B" for i in range(len(turns))])
            self.assertEqual(turns[-1]["text"], capsules.PORTAL_OUTRO)
            self.assertEqual(sum(t["text"] == capsules.PORTAL_OUTRO for t in turns), 1)

        mains = [p for p in captured["payloads"] if p["kind"] == "main"]
        digests = [p for p in captured["payloads"] if p["kind"] == "digest"]
        self.assertEqual(len(mains), 2)
        self.assertEqual(len(digests), 2)
        for p in mains:
            self.assertRegex(p["voice"], r"^edge:ru-RU-DmitryNeural\+edge:en-US-AvaMultilingualNeural$")
            self.assertIn("\nB:", p["text"])
            self.assertTrue(p["text"].endswith("Подробнее — на портале Точка.бай."))
            self.assertNotIn("кто ответит на вопрос", p["text"])
            self.assertEqual(p["text"].count(capsules.PORTAL_OUTRO), 1)
        for p in digests:
            self.assertEqual(p["voice"], "edge:ru-RU-DmitryNeural")
            self.assertTrue(p["text"].endswith(capsules.PORTAL_OUTRO))
            self.assertEqual(p["text"].count(capsules.PORTAL_OUTRO), 1)
            self.assertIn("Первое полное предложение", p["text"])
            self.assertNotIn("Второе предложение", p["text"])

        report = captured["reports"][-1]
        self.assertEqual(report["data"]["rewrite"]["llm"], 0)
        self.assertEqual(report["data"]["rewrite"]["fallback"], 4)
        self.assertTrue(all(c["engine"] == "edge" and c["rewriteMode"] == "fallback" for c in report["data"]["capsules"]))

    def test_run_with_llm_outage_falls_back_and_calls_llm_once(self):
        rc, captured = self._run(no_llm=False, llm_side_effect=llm.LlmError("quota exceeded"))
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured["payloads"]), 4)
        report = captured["reports"][-1]
        self.assertEqual(report["data"]["rewrite"]["llm"], 0)
        self.assertEqual(report["data"]["rewrite"]["fallback"], 4)
        self.assertTrue(any("LLM недоступен" in r for r in report["data"]["rewrite"]["reasons"]))
        self.assertIn("откатов LLM: 4", report["message"])


if __name__ == "__main__":
    unittest.main()
