# -*- coding: utf-8 -*-
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import capsules
from pipeline.editorial import Article
from pipeline.textnorm import normalize_for_tts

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


class MainTextTests(unittest.TestCase):
    def test_short_main_is_title_plus_first_sentence_plus_outro(self):
        a = art(
            "banks",
            title="Банкам Беларуси поставили цели на 2027-й – чего ждут по кредитам и вкладам",
            lead='Новые ориентиры затронут сразу несколько сфер банковской деятельности. "Это важно" для обычных белорусов.',
            sentences=[
                "Новые ориентиры затронут сразу несколько сфер банковской деятельности.",
                '"Это важно" для обычных белорусов.',
            ],
        )
        text = capsules.build_main_text(a)
        self.assertNotIn("Рубрика", text)
        self.assertNotIn("Главная тема", text)
        self.assertNotIn("Дайджест", text)
        self.assertIn("две тысячи двадцать седьмой", text)
        self.assertNotIn("2027", text)
        self.assertIn("Новые ориентиры затронут сразу несколько сфер банковской деятельности.", text)
        self.assertNotIn("обычных белорусов", text)
        self.assertTrue(text.endswith("Подробнее — на портале Точка.бай."))
        self.assertEqual(text.count("Подробнее — на портале Точка.бай."), 1)

    def test_extended_main_uses_two_or_three_lead_sentences(self):
        a = art(
            "ext",
            title="В Беларуси изменили правила",
            lead="Первое полное предложение. Второе полное предложение. Третье полное предложение. Четвёртое лишнее.",
            sentences=[
                "Первое полное предложение.",
                "Второе полное предложение.",
                "Третье полное предложение.",
                "Четвёртое лишнее.",
            ],
        )
        text = capsules.build_main_text(a, extended=True)
        self.assertIn("Первое полное предложение.", text)
        self.assertIn("Второе полное предложение.", text)
        self.assertIn("Третье полное предложение.", text)
        self.assertNotIn("Четвёртое лишнее.", text)
        self.assertTrue(text.endswith("Подробнее — на портале Точка.бай."))
        self.assertEqual(capsules.build_extended_text(art("one", title="Заголовок", lead="Одно предложение.", sentences=["Одно предложение."])), "")

    def test_main_uses_only_complete_sentences(self):
        a = art(
            "truncated",
            title="Новость с обрезанным анонсом",
            lead="Первое полное предложение анонса. Второе полное предложение анонса. Обрезанный хвост без точки",
            sentences=["Первое полное предложение анонса.", "Второе полное предложение анонса."],
        )
        text = capsules.build_main_text(a)
        self.assertIn("Первое полное предложение анонса.", text)
        self.assertNotIn("Второе полное предложение", text)
        self.assertNotIn("Обрезанный хвост", text)
        self.assertNotIn("Рубрика", text)

    def test_main_script_clipped_to_safe_length(self):
        long_lead = " ".join(["Длинное предложение про важные изменения в экономике."] * 30)
        a = art("long", title="Очень длинный материал про изменения в экономике", lead=long_lead, sentences=[long_lead])
        text = capsules.build_main_text(a)
        self.assertLess(len(text), 1000)
        self.assertTrue(text.endswith("Подробнее — на портале Точка.бай."))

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

    def test_digest_has_no_announcements_and_one_outro(self):
        items = self._items()
        text = capsules.build_digest_text(items)
        self.assertNotIn("Дайджест", text)
        self.assertNotIn("Новости Точки Звучит", text)
        self.assertNotIn("Рубрика", text)
        for a in items:
            self.assertIn(normalize_for_tts(a.title), text)
            self.assertIn(normalize_for_tts(a.sentences[0]), text)
        self.assertNotIn("Второе предложение", text)
        self.assertTrue(text.endswith("Подробнее — на портале Точка.бай."))
        self.assertEqual(text.count("Подробнее — на портале Точка.бай."), 1)
        self.assertNotIn("2027-й", text)
        self.assertIn("две тысячи двадцать седьмой", text)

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
        self.assertEqual(capsules.build_digest_text([]), "")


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
