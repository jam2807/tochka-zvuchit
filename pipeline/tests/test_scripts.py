# -*- coding: utf-8 -*-
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import capsules, newstext
from pipeline.editorial import Article

NOW = 1_800_000_000


def art(
    guid: str,
    *,
    title: str,
    lead: str,
    rubric: str = "economics",
    published_at: int = NOW,
    sentences: list[str] | None = None,
) -> Article:
    link = f"https://tochka.by/articles/{rubric}/{guid}/"
    return Article(
        guid=link,
        title=title,
        link=link,
        lead=lead,
        category=capsules_label(rubric),
        rubric=rubric,
        published_at=published_at,
        sentences=sentences if sentences is not None else [lead],
    )


def capsules_label(rubric: str) -> str:
    from pipeline.editorial import rubric_label

    return rubric_label(rubric)


class MainFallbackTextTests(unittest.TestCase):
    def test_fallback_main_is_dialogue_from_clean_title_and_lead(self):
        a = art(
            "banks",
            title="Банкам Беларуси поставили цели на 2027-й – чего ждут по кредитам и вкладам",
            lead="Новые ориентиры затронут сразу несколько сфер банковской деятельности. Изменения заметят и обычные белорусы.",
            sentences=[
                "Новые ориентиры затронут сразу несколько сфер банковской деятельности.",
                "Изменения заметят и обычные белорусы.",
            ],
        )
        turns = newstext.fallback_main_turns(title=a.title, lead=a.lead)
        self.assertGreaterEqual(len(turns), 2)
        self.assertEqual([t["speaker"] for t in turns], ["A", "B"][: len(turns)] if len(turns) == 2 else ["A", "B", "A"])
        self.assertEqual(turns[0]["speaker"], "A")
        self.assertEqual(turns[1]["speaker"], "B")
        full_text = " ".join(t["text"] for t in turns)
        self.assertNotIn("чего ждут", full_text)
        self.assertNotIn("кредитам и вкладам", full_text)
        # Для edge-tts числа остаются цифрами (не «две тысячи двадцать седьмой»).
        self.assertIn("2027", full_text)
        self.assertNotIn("две тысячи двадцать седьмой", full_text)
        self.assertNotIn("Подробнее — на портале Точка.бай.", full_text)

    def test_outro_is_added_once_to_transcript(self):
        a = art("short", title="В Беларуси изменили правила", lead="Первое полное предложение. Второе полное предложение.")
        turns = newstext.fallback_main_turns(title=a.title, lead=a.lead)
        turns = turns + [{"speaker": "A", "text": capsules.PORTAL_OUTRO}]
        transcript = newstext.main_transcript(turns)
        self.assertEqual(transcript.count(capsules.PORTAL_OUTRO), 1)
        self.assertTrue(transcript.splitlines()[-1].startswith("A: Подробнее — на портале Точка.бай."))

    def test_fallback_main_handles_single_short_lead(self):
        a = art("one", title="Заголовок материала", lead="Одно предложение.", sentences=["Одно предложение."])
        turns = newstext.fallback_main_turns(title=a.title, lead=a.lead)
        self.assertGreaterEqual(len(turns), 2)
        self.assertEqual({t["speaker"] for t in turns}, {"A", "B"})
        self.assertLessEqual(sum(newstext.word_count(t["text"]) for t in turns), 85)

    def test_fallback_main_does_not_repeat_similar_title_and_lead(self):
        a = art(
            "same",
            title="Минск обойдётся без части специалистов",
            lead="Минск обойдётся без части специалистов. Какие профессии будут востребованы, рассказали в комитете по труду.",
            sentences=[
                "Минск обойдётся без части специалистов.",
                "Какие профессии будут востребованы, рассказали в комитете по труду.",
            ],
        )
        turns = newstext.fallback_main_turns(title=a.title, lead=a.lead)
        joined = " ".join(t["text"] for t in turns)
        self.assertEqual(joined.count("Минск обойдётся без части специалистов"), 1)

    def test_clean_title_strips_clickbait_and_source_tails(self):
        self.assertEqual(
            newstext.clean_title("У БАТЭ сменился владелец — кто взял клуб под своё крыло"),
            "У БАТЭ сменился владелец.",
        )
        self.assertEqual(
            newstext.clean_title("Банкам поставили цели – чего ждут по кредитам"),
            "Банкам поставили цели.",
        )
        self.assertEqual(newstext.clean_title("Новость дня | tochka.by"), "Новость дня.")
        self.assertEqual(newstext.clean_title("У БАТЭ сменился владелец — подробности"), "У БАТЭ сменился владелец — подробности.")

    def test_clean_speech_text_removes_attribution_with_latin(self):
        cleaned = newstext.clean_speech_text(
            "Одна из самых обсуждаемых в Голливуде пар объединились в бизнесе: о первой коллаборации актера и модели пишет The Cut."
        )
        self.assertIn("объединились в бизнесе", cleaned)
        self.assertNotIn("The Cut", cleaned)
        self.assertNotIn("пишет", cleaned)
        self.assertTrue(cleaned.endswith("."))
        cleaned2 = newstext.clean_speech_text(
            "С 2027 года вступают новые правила Международной ассоциации воздушного транспорта (IATA), пишет АТОР."
        )
        self.assertIn("новые правила", cleaned2)
        self.assertNotIn("IATA", cleaned2)
        self.assertNotIn("пишет", cleaned2)
        self.assertNotIn("АТОР", cleaned2)
        self.assertTrue(cleaned2.endswith("."))

    def test_main_meta_and_sources(self):
        a = art("banks", title="Заголовок материала достаточной длины", lead="Анонс материала.", published_at=NOW - 5)
        meta = capsules.main_capsule_meta(a)
        self.assertEqual(meta["kind"], "main")
        self.assertEqual(meta["rubric"], "Деньги")
        self.assertEqual(meta["link"], a.link)
        self.assertEqual(meta["publishedAt"], NOW - 5)
        self.assertEqual(len(meta["sources"]), 1)
        self.assertEqual(meta["sources"][0]["guid"], a.guid)
        self.assertEqual(meta["sources"][0]["link"], a.link)
        self.assertLessEqual(len(meta["title"]), 240)


class DigestTextTests(unittest.TestCase):
    def _items(self):
        return [
            art(
                "a",
                title="Банкам поставили цели на 2027-й",
                lead="Новые ориентиры затронут банки. Второе предложение.",
                sentences=["Новые ориентиры затронут банки.", "Второе предложение."],
                rubric="economics",
            ),
            art("b", title="Наушники AirPods Pro 3 засоряют память iPhone", lead="Пользователи заметили странную проблему.", rubric="technology"),
            art("c", title="Водители больше не будут лично проходить ТО", lead="Изменения не будут глобальными.", rubric="drive"),
            art("d", title="Под Вилейкой появился новогодний Диснейленд", lead="Там можно увидеть ледяные скульптуры.", rubric="life"),
        ]

    def test_digest_uses_connectors_one_outro_and_raw_numbers(self):
        items = self._items()
        sources = [{"title": a.title, "lead": a.lead, "context": a.lead} for a in items]
        texts = newstext.fallback_digest_items(sources)
        self.assertEqual(len(texts), len(items))
        text = newstext.build_digest_text(texts, key="|".join(a.guid for a in items))
        self.assertNotIn("Дайджест", text)
        self.assertNotIn("Новости Точки Звучит", text)
        self.assertNotIn("Рубрика", text)
        for item in texts:
            self.assertIn(item, text)
        # Числа остаются цифрами — для edge-tts; словами их раскрывает только резерв.
        self.assertIn("2027", text)
        self.assertNotIn("две тысячи двадцать седьмой", text)
        # Второе предложение в дайджест не попадает.
        self.assertNotIn("Второе предложение", text)
        self.assertTrue(text.endswith(capsules.PORTAL_OUTRO))
        self.assertEqual(text.count(capsules.PORTAL_OUTRO), 1)
        connectors = newstext.pick_digest_connectors("|".join(a.guid for a in items))
        for prefix in connectors[1:]:
            self.assertIn(prefix.strip(), text)

    def test_digest_item_connectors_are_deterministic_for_key(self):
        items = ["Первая короткая новость дня.", "Вторая короткая новость дня.", "Третья короткая новость дня."]
        a = newstext.build_digest_text(items, key="same")
        b = newstext.build_digest_text(items, key="same")
        self.assertEqual(a, b)
        self.assertEqual(a.count(capsules.PORTAL_OUTRO), 1)

    def test_digest_meta_uses_freshest_date_and_all_sources(self):
        items = self._items()
        items[2].published_at = NOW - 100
        items[3].published_at = NOW - 10
        meta = capsules.digest_capsule_meta(items)
        self.assertEqual(meta["kind"], "digest")
        self.assertEqual(meta["rubric"], "Дайджест")
        self.assertTrue(meta["title"].startswith("Дайджест: "))
        self.assertEqual(meta["publishedAt"], NOW)
        self.assertEqual(len(meta["sources"]), 4)
        self.assertEqual(meta["link"], items[0].link)
        self.assertLessEqual(len(meta["title"]), 240)

    def test_empty_digest(self):
        self.assertEqual(newstext.build_digest_text([]), "")


class IdTests(unittest.TestCase):
    def test_stable_id_matches_worker_regex(self):
        cid1 = capsules.make_capsule_id("main", "https://tochka.by/articles/life/a/", NOW)
        cid2 = capsules.make_capsule_id("main", "https://tochka.by/articles/life/a/", NOW)
        cid3 = capsules.make_capsule_id("main", "https://tochka.by/articles/life/b/", NOW)
        self.assertEqual(cid1, cid2)
        self.assertNotEqual(cid1, cid3)
        self.assertRegex(cid1, r"^main_\d{10}_[0-9a-f]{6}$")
        digest = capsules.make_capsule_id("digest", "a|b", NOW)
        self.assertRegex(digest, r"^digest_\d{10}_[0-9a-f]{6}$")
        analysis = capsules.make_capsule_id("analysis", "a|b", NOW)
        self.assertRegex(analysis, r"^analysis_\d{10}_[0-9a-f]{6}$")
        self.assertLessEqual(len(cid1), 81)
        self.assertRegex(cid1, r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")
        self.assertRegex(digest, r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")
        self.assertRegex(analysis, r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")

    def test_title_clipping(self):
        long = "Очень длинный заголовок " * 30
        self.assertLessEqual(len(capsules.clip_text(long, 230)), 231)
        self.assertTrue(capsules.clip_text(long, 230).endswith("…"))


if __name__ == "__main__":
    unittest.main()
