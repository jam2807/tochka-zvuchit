# -*- coding: utf-8 -*-
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import capsules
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


class MainTextTests(unittest.TestCase):
    def test_main_script_uses_title_lead_and_normalizes_numbers(self):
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
        self.assertIn("Рубрика «Деньги»", text)
        self.assertIn("две тысячи двадцать седьмой", text)
        self.assertNotIn("2027", text)
        self.assertIn("Новые ориентиры затронут сразу несколько сфер банковской деятельности.", text)
        self.assertIn("«Это важно» для обычных белорусов.", text)
        self.assertTrue(text.endswith("Подробнее — на портале Точка.бай."))

    def test_main_script_uses_only_complete_sentences(self):
        a = art(
            "truncated",
            title="Новость с обрезанным анонсом",
            lead="Первое полное предложение анонса. Второе полное предложение анонса. Обрезанный хвост без точки",
            sentences=["Первое полное предложение анонса.", "Второе полное предложение анонса."],
        )
        text = capsules.build_main_text(a)
        self.assertIn("Первое полное предложение анонса.", text)
        self.assertIn("Второе полное предложение анонса.", text)
        self.assertNotIn("Обрезанный хвост", text)

    def test_main_script_clipped_to_safe_length(self):
        long_lead = " ".join(["Длинное предложение про важные изменения в экономике."] * 30)
        a = art(
            "long",
            title="Очень длинный материал про изменения в экономике",
            lead=long_lead,
            sentences=[long_lead],
        )
        text = capsules.build_main_text(a)
        self.assertLessEqual(len(text), 5000)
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
            art("a", title="Банкам поставили цели на 2027-й", lead="Новые ориентиры затронут банки.", rubric="economics"),
            art("b", title="Наушники AirPods Pro 3 засоряют память iPhone", lead="Пользователи заметили странную проблему.", rubric="technology"),
            art("c", title="Водители больше не будут лично проходить ТО", lead="Изменения не будут глобальными.", rubric="drive"),
            art("d", title="Под Вилейкой появился новогодний Диснейленд", lead="Там можно увидеть ледяные скульптуры.", rubric="life"),
        ]

    def test_digest_has_up_to_four_items_and_outro(self):
        items = self._items()
        text = capsules.build_digest_text(items)
        self.assertTrue("Дайджест" in text or "Новости Точки Звучит" in text)
        from pipeline.textnorm import normalize_for_tts

        for a in items:
            self.assertIn(normalize_for_tts(a.title), text)
            self.assertIn(f"Рубрика «{a.rubric_label}»", text)
        self.assertTrue(text.endswith("Подробности — на портале Точка.бай."))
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
        # Контракт Worker: /^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$/
        self.assertLessEqual(len(cid1), 81)
        self.assertRegex(cid1, r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")
        self.assertRegex(digest, r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")

    def test_title_clipping(self):
        long = "Очень длинный заголовок " * 30
        self.assertLessEqual(len(capsules.clip_text(long, 230)), 231)
        self.assertTrue(capsules.clip_text(long, 230).endswith("…"))


if __name__ == "__main__":
    unittest.main()
