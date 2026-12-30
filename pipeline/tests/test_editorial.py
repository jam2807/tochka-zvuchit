# -*- coding: utf-8 -*-
import sys
import unittest
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import editorial
from pipeline.editorial import Article, choose_capsule_plan, evaluate_article, parse_rss, select_digest

NOW = int(datetime(2026, 12, 29, 20, 15, tzinfo=timezone.utc).timestamp())


def _rfc(ts: int) -> str:
    return format_datetime(datetime.fromtimestamp(ts, tz=timezone.utc))


def _item(
    *,
    title: str,
    link: str,
    desc: str = "",
    cats: tuple[str, ...] = (),
    ts: int = NOW - 600,
) -> str:
    cat_xml = "".join(f"<category>{escape(c)}</category>" for c in cats)
    return (
        "<item>"
        f"<title>{escape(title)}</title>"
        f"<link>{escape(link)}</link>"
        f"<description>{escape(desc)}</description>"
        f"{cat_xml}"
        f"<pubDate>{escape(_rfc(ts))}</pubDate>"
        "</item>"
    )


def _rss(items: list[str]) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>tochka.by</title>'
        + "".join(items)
        + "</channel></rss>"
    )


def make_fixture() -> str:
    items = [
        _item(
            title='У "Умки" выйдет продолжение – что известно про вторую часть',
            link="https://tochka.by/articles/weekend/umka_2/?utm_source=rss",
            desc="<p>Историю этого медвежонка знают и любят если не все, то почти все.</p>",
            cats=("Уик-энд",),
            ts=NOW - 100,
        ),
        _item(
            title="Банкам Беларуси поставили цели на 2027-й – чего ждут по кредитам и вкладам",
            link="https://tochka.by/articles/economics/banks_2027/",
            desc='Новые ориентиры затронут сразу несколько сфер банковской деятельности и будут касаться в том числе обычных белорусов. &quot;Это важно&quot;. Хвост обрезан на полусло',
            cats=("Деньги",),
            ts=NOW - 200,
        ),
        _item(
            title="Наушники AirPods Pro 3 засоряют память iPhone на сотню гигабайт",
            link="https://tochka.by/articles/technology/airpods_3/",
            desc="Исправить проблему навсегда у пользователей пока не получилось, удалось лишь на время пофиксить баг.",
            cats=("Техника",),
            ts=NOW - 300,
        ),
        _item(
            title="Водители больше не будут лично проходить ТО – что меняется",
            link="https://tochka.by/articles/drive/to_rules/",
            desc="Изменения, обещают, не будут глобальными и не увеличат время прохождения ТО.",
            cats=("Драйв",),
            ts=NOW - 400,
        ),
        _item(
            title="Какие авто с пробегом белорусы выбирают чаще всего – топ-10 с ценами",
            link="https://tochka.by/articles/drive/used_cars_top10/",
            desc="В числе фаворитов – проверенные временем модели.",
            cats=("Драйв",),
            ts=NOW - 500,
        ),
        _item(
            title="Лучшую почтовую марку 2026 года выбрали в Беларуси",
            link="https://tochka.by/articles/life/stamp_2026/",
            desc="За звание лучшей боролись выпуски на самые разные темы.",
            cats=("Жизнь",),
            ts=NOW - 600,
        ),
        # Запрещённые рубрики.
        _item(
            title="Девушка после тяжелой травмы снова затанцевала – ее спасли врачи",
            link="https://tochka.by/articles/health/saved_dance/",
            desc="Пациентка почти месяц провела в реанимации.",
            cats=("Здоровье",),
            ts=NOW - 100,
        ),
        _item(
            title="Гороскоп для всех знаков зодиака: вот кого ждет сюрприз",
            link="https://tochka.by/articles/astrology/horoscope/",
            desc="Узнайте, что приготовили звезды.",
            cats=("Звезды подскажут",),
            ts=NOW - 100,
        ),
        _item(
            title="Депутаты приняли решение в первом чтении",
            link="https://tochka.by/articles/politics/vote/",
            desc="Заседание прошло в Минске.",
            cats=("Власть",),
            ts=NOW - 100,
        ),
        _item(
            title="Что случилось на трассе под Минском",
            link="https://tochka.by/articles/incidents/road/",
            desc="Подробности уточняются.",
            cats=("Происшествия",),
            ts=NOW - 100,
        ),
        # Стоп-слова в разрешённой рубрике.
        _item(
            title='Мерил Стрип и Мартин Шорт могли расстаться после семейной трагедии актера',
            link="https://tochka.by/articles/lifestyle/strip/",
            desc="Голливудские звезды, по словам инсайдеров, решили сделать перерыв.",
            cats=("Лайфстайл",),
            ts=NOW - 100,
        ),
        _item(
            title="Тепло праздника: Дмитрий Лукашенко навестил воспитанников центра",
            link="https://tochka.by/articles/life/lukashenko_visit/",
            desc="Председатель клуба поздравил детей с праздниками.",
            cats=("Жизнь",),
            ts=NOW - 100,
        ),
        _item(
            title="Блогеры и партнеры МТС собрали более 550 кг подарков для детей",
            link="https://tochka.by/articles/life/mts_gifts/",
            desc="Все началось с формата распаковки наоборот.",
            cats=("Жизнь",),
            ts=NOW - 100,
        ),
        # Старое.
        _item(
            title="Старая новость, которая уже не должна попасть в эфир",
            link="https://tochka.by/articles/life/old_news/",
            desc="Эта новость опубликована слишком давно.",
            cats=("Жизнь",),
            ts=NOW - 40 * 3600,
        ),
        # Не ссылка на статью tochka.by.
        _item(
            title="Внешняя ссылка, которая не должна попасть в ленту",
            link="https://example.com/articles/life/external/",
            desc="Это не портал Точка.",
            cats=("Жизнь",),
            ts=NOW - 100,
        ),
    ]
    return _rss(items)


class RssParsingTests(unittest.TestCase):
    def test_parse_rss_fields_and_cleanup(self):
        arts = parse_rss(make_fixture())
        self.assertGreaterEqual(len(arts), 10)
        first = arts[0]
        self.assertEqual(first.rubric, "weekend")
        self.assertEqual(first.rubric_label, "Уик-энд")
        # Ссылка канонизирована: https, без www, без query, со слешем в конце.
        self.assertEqual(first.link, "https://tochka.by/articles/weekend/umka_2/")
        self.assertEqual(first.guid, first.link)
        # RSS не содержит guid — используется каноническая ссылка.
        self.assertNotIn("example.com", " ".join(a.link for a in arts))

    def test_clean_text_unescapes_entities_and_strips_html(self):
        arts = parse_rss(make_fixture())
        banks = next(a for a in arts if a.rubric == "economics")
        self.assertIn("«Это важно»".replace("«", '"').replace("»", '"'), banks.lead)
        self.assertNotIn("&quot;", banks.lead)
        self.assertNotIn("<p>", banks.lead)
        # Обрезанный хвост не попадает в законченные предложения.
        self.assertEqual(len(banks.sentences), 2)
        self.assertTrue(banks.sentences[-1].endswith('"Это важно".'))

    def test_entity_double_unescape_and_truncated_lead(self):
        raw = _rss(
            [
                _item(
                    title="Заголовок с &amp;quot;кавычками&amp;quot; и числом 2027",
                    link="https://tochka.by/articles/life/entities/",
                    desc="Первое предложение достаточно длинное. &amp;quot;Второе&amp;quot; предложение тоже есть. Обрезанный хвост без точки",
                    cats=("Жизнь",),
                    ts=NOW - 50,
                )
            ]
        )
        art = parse_rss(raw)[0]
        self.assertIn('"кавычками"', art.title)
        self.assertEqual(len(art.sentences), 2)
        self.assertIn('"Второе"', art.lead)

    def test_truncated_single_sentence_usable(self):
        raw = _rss(
            [
                _item(
                    title="Новость с одним длинным обрезанным предложением",
                    link="https://tochka.by/articles/life/truncated_one/",
                    desc="В Минске открыли новую площадку для зимних развлечений, где каждый найдет занятие по душе, а вход",
                    cats=("Жизнь",),
                    ts=NOW - 50,
                )
            ]
        )
        art = parse_rss(raw)[0]
        # Нет знака конца предложения — complete_sentences пуст, но анонс пригоден.
        self.assertEqual(art.sentences, [])
        ok, reason = evaluate_article(art, NOW)
        self.assertTrue(ok, reason)
        usable = editorial.usable_lead_sentences(art)
        self.assertEqual(len(usable), 1)
        self.assertTrue(usable[0].endswith("."))
        self.assertNotIn("вход.", usable[0][-20:])

    def test_short_or_empty_lead_rejected(self):
        raw = _rss(
            [
                _item(
                    title="Новость без описания вообще",
                    link="https://tochka.by/articles/life/no_lead/",
                    desc="",
                    cats=("Жизнь",),
                    ts=NOW - 50,
                )
            ]
        )
        art = parse_rss(raw)[0]
        ok, reason = evaluate_article(art, NOW)
        self.assertFalse(ok)
        self.assertEqual(reason, "no_lead")


class FilterTests(unittest.TestCase):
    def test_live_like_fixture_safety(self):
        arts = parse_rss(make_fixture())
        eligible, rejected = editorial.filter_eligible(arts, NOW)
        titles = [a.title for a in eligible]
        self.assertIn('У "Умки" выйдет продолжение – что известно про вторую часть', titles)
        self.assertIn("Банкам Беларуси поставили цели на 2027-й – чего ждут по кредитам и вкладам", titles)
        self.assertIn("Наушники AirPods Pro 3 засоряют память iPhone на сотню гигабайт", titles)
        self.assertIn("Водители больше не будут лично проходить ТО – что меняется", titles)
        self.assertIn("Лучшую почтовую марку 2026 года выбрали в Беларуси", titles)

        joined = "\n".join(titles)
        for forbidden in (
            "травмы",
            "Гороскоп",
            "Депутаты",
            "трассе",
            "Мерил Стрип",
            "Лукашенко",
            "МТС",
            "Старая новость",
            "Внешняя ссылка",
        ):
            self.assertNotIn(forbidden, joined)

        # Все допущенные — только из белого списка рубрик.
        self.assertTrue(all(a.rubric in editorial.RUBRICS for a in eligible))
        # Причины отказа заполнены.
        reasons = {r["title"]: r["reason"] for r in rejected}
        self.assertEqual(reasons["Девушка после тяжелой травмы снова затанцевала – ее спасли врачи"], "rubric_not_allowed")
        self.assertEqual(reasons["Гороскоп для всех знаков зодиака: вот кого ждет сюрприз"], "rubric_not_allowed")
        self.assertEqual(reasons["Старая новость, которая уже не должна попасть в эфир"], "too_old")
        self.assertTrue(reasons["Мерил Стрип и Мартин Шорт могли расстаться после семейной трагедии актера"].startswith("stop_word:"))
        self.assertTrue(reasons["Тепло праздника: Дмитрий Лукашенко навестил воспитанников центра"].startswith("stop_word:"))

    def test_url_slug_fallback_and_banned_slug(self):
        # Неизвестная метка категории, но разрешённый слаг life — допускаем.
        raw = _rss(
            [
                _item(
                    title="Полезная история про городские пространства",
                    link="https://tochka.by/articles/life/new_park/",
                    desc="В городе открыли новое общественное пространство для прогулок.",
                    cats=("Общество",),
                    ts=NOW - 50,
                )
            ]
        )
        art = parse_rss(raw)[0]
        self.assertEqual(art.rubric, "life")
        self.assertTrue(evaluate_article(art, NOW)[0])

        # Разрешённая метка, но запрещённый слаг health — отклоняем.
        raw2 = _rss(
            [
                _item(
                    title="История о том, как важно следить за собой",
                    link="https://tochka.by/articles/health/important/",
                    desc="Врачи рассказали о простых привычках на каждый день.",
                    cats=("Жизнь",),
                    ts=NOW - 50,
                )
            ]
        )
        art2 = parse_rss(raw2)[0]
        self.assertIsNone(art2.rubric)
        self.assertFalse(evaluate_article(art2, NOW)[0])

    def test_wrong_host_and_bad_dates(self):
        raw = _rss(
            [
                _item(
                    title="Новость с внешнего сайта, не с портала",
                    link="https://evil-tochka.by/articles/life/x/",
                    desc="Текст анонса достаточной длины.",
                    cats=("Жизнь",),
                    ts=NOW - 50,
                ),
                _item(
                    title="Новость из будущего, которого ещё не случилось",
                    link="https://tochka.by/articles/life/future/",
                    desc="Текст анонса достаточной длины.",
                    cats=("Жизнь",),
                    ts=NOW + 5 * 3600,
                ),
            ]
        )
        arts = parse_rss(raw)
        self.assertEqual(len(arts), 1)  # внешний хост отброшен при разборе
        ok, reason = evaluate_article(arts[0], NOW)
        self.assertFalse(ok)
        self.assertEqual(reason, "future_date")

    def test_stop_word_boundaries(self):
        self.assertIsNone(editorial.find_stop_word("Короткий обзор новых наушников", "Звук стал чище, а цена доступнее."))
        self.assertIsNotNone(editorial.find_stop_word("Крупная авария на трассе", "Движение перекрыто."))
        # «суд» не должен срабатывать на «судя по всему».
        self.assertIsNone(editorial.find_stop_word("Судя по всему, зима будет снежной", "Синоптики дали прогноз."))


def art(guid: str, rubric: str, ts: int, title: str | None = None) -> Article:
    return Article(
        guid=guid,
        title=title or f"Заголовок материала {guid}",
        link=f"https://tochka.by/articles/{rubric}/{guid}/",
        lead="Полный анонс материала достаточной длины.",
        category=editorial.rubric_label(rubric),
        rubric=rubric,
        published_at=ts,
        sentences=["Полный анонс материала достаточной длины."],
    )


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.items = [
            art("a", "drive", 1000),
            art("b", "drive", 990),
            art("c", "economics", 980),
            art("d", "life", 970),
            art("e", "technology", 960),
            art("f", "drive", 950),
        ]

    def test_digest_prefers_rubric_diversity(self):
        picked = select_digest(self.items, 4)
        self.assertEqual([a.guid for a in picked], ["a", "c", "d", "e"])
        picked5 = select_digest(self.items, 5)
        self.assertEqual([a.guid for a in picked5], ["a", "b", "c", "d", "e"])
        self.assertEqual({a.guid for a in picked5}, {"a", "b", "c", "d", "e"})
        picked_sorted = sorted(picked, key=lambda a: a.published_at, reverse=True)
        self.assertEqual([a.guid for a in picked], [a.guid for a in picked_sorted])

    def test_digest_smaller_than_limit(self):
        items = [art("a", "drive", 1000), art("b", "life", 900), art("c", "drive", 800)]
        self.assertEqual([a.guid for a in select_digest(items, 4)], ["a", "b", "c"])

    def test_choose_plan_main_from_new_and_digest(self):
        plan = choose_capsule_plan(self.items, {"b"}, [])
        self.assertEqual(plan["main"].guid, "b")
        self.assertEqual([a.guid for a in plan["digest"]], ["a", "c", "d", "e"])
        self.assertIsNone(plan["digest_skip_reason"])

    def test_choose_plan_skips_same_recent_digest(self):
        recent = [
            {"id": "d1", "kind": "digest", "sourceGuids": ["a", "c", "d", "e"]},
            {"id": "m1", "kind": "main", "sourceGuids": ["a"]},
        ]
        plan = choose_capsule_plan(self.items, {"b"}, recent)
        self.assertEqual(plan["main"].guid, "b")
        self.assertEqual(plan["digest"], [])
        self.assertEqual(plan["digest_skip_reason"], "same_as_recent")

    def test_choose_plan_new_digest_after_new_article(self):
        recent = [{"id": "d1", "kind": "digest", "sourceGuids": ["a", "c", "d", "e"]}]
        # Новая статья из новой рубрики (sport) входит в верхнюю четвёрку и
        # вытесняет technology (e) — набор изменился, дайджест собирается.
        items = self.items + [art("g", "sport", 985)]
        plan = choose_capsule_plan(items, {"g"}, recent)
        self.assertEqual(plan["main"].guid, "g")
        self.assertEqual([a.guid for a in plan["digest"]], ["a", "g", "c", "d"])
        self.assertIsNone(plan["digest_skip_reason"])
        # Новая статья той же рубрики drive, что уже представлена свежей a,
        # не меняет четвёрку лучших — дайджест пропускается как повтор.
        items2 = self.items + [art("b2", "drive", 940)]
        plan2 = choose_capsule_plan(items2, {"b2"}, recent)
        self.assertEqual(plan2["main"].guid, "b2")
        self.assertEqual(plan2["digest_skip_reason"], "same_as_recent")
        # А новая статья в новой рубрике (sport) — меняет набор.
        plan3 = choose_capsule_plan(items, {"g"}, [{"id": "d1", "kind": "digest", "sourceGuids": ["a", "g", "c", "d"]}])
        self.assertEqual(plan3["digest_skip_reason"], "same_as_recent")

    def test_choose_plan_not_enough_items(self):
        plan = choose_capsule_plan([art("a", "life", 10)], {"a"}, [])
        self.assertEqual(plan["main"].guid, "a")
        self.assertEqual(plan["digest"], [])
        self.assertEqual(plan["digest_skip_reason"], "not_enough_items")

    def test_choose_plan_force_semantics_via_none_recent(self):
        # При recent=None повтор не проверяется — дайджест собирается.
        plan = choose_capsule_plan(self.items, {"b"}, None)
        self.assertEqual(len(plan["digest"]), 4)
        self.assertIsNone(plan["digest_skip_reason"])


if __name__ == "__main__":
    unittest.main()
