# -*- coding: utf-8 -*-
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline.textnorm import (
    cardinal,
    normalize_for_tts,
    ordinal,
    plural,
    split_tts_lines,
)


class NumbersTests(unittest.TestCase):
    def test_plural_forms(self):
        forms = ("рубль", "рубля", "рублей")
        cases = {
            0: "рублей", 1: "рубль", 2: "рубля", 4: "рубля", 5: "рублей",
            11: "рублей", 12: "рублей", 14: "рублей", 21: "рубль", 22: "рубля",
            25: "рублей", 101: "рубль", 111: "рублей", 1001: "рубль",
        }
        for n, expected in cases.items():
            self.assertEqual(plural(n, forms), expected, n)

    def test_cardinal(self):
        self.assertEqual(cardinal(0), "ноль")
        self.assertEqual(cardinal(21), "двадцать один")
        self.assertEqual(cardinal(1000), "одна тысяча")
        self.assertEqual(cardinal(2500, "f"), "две тысячи пятьсот")
        self.assertEqual(cardinal(2027), "две тысячи двадцать семь")
        self.assertEqual(cardinal(1_000_000), "один миллион")
        self.assertEqual(cardinal(-5), "минус пять")
        self.assertEqual(cardinal(1_000_000_000), "один миллиард")

    def test_ordinal(self):
        self.assertEqual(ordinal(2027), "две тысячи двадцать седьмой")
        self.assertEqual(ordinal(2026, "m_gen"), "две тысячи двадцать шестого")
        self.assertEqual(ordinal(1, "m_gen"), "первого")
        self.assertEqual(ordinal(3, "m_gen"), "третьего")
        self.assertEqual(ordinal(40), "сороковой")
        self.assertEqual(ordinal(2000), "двухтысячный")

    def test_normalize_years_and_ordinals(self):
        self.assertEqual(
            normalize_for_tts("Банкам Беларуси поставили цели на 2027-й – чего ждут по кредитам и вкладам"),
            "Банкам Беларуси поставили цели на две тысячи двадцать седьмой — чего ждут по кредитам и вкладам",
        )
        self.assertEqual(
            normalize_for_tts("Лучшую почтовую марку 2026 года выбрали в Беларуси"),
            "Лучшую почтовую марку две тысячи двадцать шестого года выбрали в Беларуси",
        )
        self.assertEqual(
            normalize_for_tts("В 2027 г. и к 2030 году"),
            "В две тысячи двадцать седьмом году и к две тысячи тридцатом году",
        )

    def test_currency_and_percent(self):
        self.assertEqual(
            normalize_for_tts('Белоруска выиграла почти $10 000 в "Что? Где? Когда?" – какой был вопрос'),
            "Белоруска выиграла почти десять тысяч долларов в «Что? Где? Когда?» — какой был вопрос",
        )
        self.assertEqual(
            normalize_for_tts("Цена 10 тыс. руб. и 2 млн долларов"),
            "Цена десять тысяч рублей и два миллиона долларов",
        )
        self.assertIn("пятнадцать целых пять десятых процента", normalize_for_tts("Скидка 15,5%"))
        self.assertIn("пять — десять процентов", normalize_for_tts("Скидка 5-10%"))

    def test_dates_times_units_and_ranges(self):
        self.assertEqual(
            normalize_for_tts("С 1 января 2026 года"),
            "С первого января две тысячи двадцать шестого года",
        )
        self.assertIn("пятнадцатого марта две тысячи двадцать седьмого года", normalize_for_tts("15.03.2027"))
        self.assertEqual(normalize_for_tts("9:30"), "девять часов тридцать минут")
        self.assertEqual(normalize_for_tts("22 минуты"), "двадцать две минуты")
        self.assertEqual(normalize_for_tts("1 секунда"), "одна секунда")
        self.assertEqual(normalize_for_tts("1,5 кг"), "одна целая пять десятых килограмма")
        self.assertEqual(normalize_for_tts("5 км/ч"), "пять километров в час")
        self.assertEqual(normalize_for_tts("3–4 дня"), "три — четыре дня")
        self.assertEqual(normalize_for_tts("21-летие"), "двадцать один год")
        self.assertEqual(normalize_for_tts("-10 °C"), "минус десять °C")

    def test_abbreviations_and_quotes(self):
        out = normalize_for_tts("и т.д. и т.п., т.е. № 5, 100 чел.")
        self.assertIn("и так далее", out)
        self.assertIn("и тому подобное", out)
        self.assertIn("то есть", out)
        self.assertIn("номер пять", out)
        self.assertIn("сто человек", out)

    def test_no_letters_left_in_numbers(self):
        src = "В 2027 году инфляция 5-10%, цены $10 000, 15,5%, 22 минуты, 10 000 рублей"
        out = normalize_for_tts(src)
        for token in ("2027", "5-10", "$", "%", "10 000", "15,5"):
            self.assertNotIn(token, out)
        self.assertIn("две тысячи двадцать седьмом году", out)
        self.assertIn("десять тысяч долларов", out)


class LineSplitTests(unittest.TestCase):
    def test_keeps_quoted_question_together(self):
        text = "Белоруска выиграла почти десять тысяч долларов в «Что? Где? Когда?» — какой был вопрос."
        lines = split_tts_lines(text)
        self.assertEqual(len(lines), 1)
        self.assertIn("«Что? Где? Когда?»", lines[0])

    def test_splits_sentences(self):
        lines = split_tts_lines("Главная тема. Рубрика «Деньги». Банкам поставили цели.")
        self.assertEqual(lines, ["Главная тема.", "Рубрика «Деньги».", "Банкам поставили цели."])

    def test_long_sentence_is_wrapped(self):
        text = "Очень длинное предложение, " + ", ".join(["слово"] * 80) + "."
        lines = split_tts_lines(text, max_len=200)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(len(line) <= 200 for line in lines))
        self.assertEqual(" ".join(lines).replace("  ", " "), text.replace("  ", " "))

    def test_empty(self):
        self.assertEqual(split_tts_lines(""), [])
        self.assertEqual(split_tts_lines("   "), [])


if __name__ == "__main__":
    unittest.main()
