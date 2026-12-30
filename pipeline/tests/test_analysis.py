# -*- coding: utf-8 -*-
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import analysis, editorial, llm
from pipeline.editorial import Article

NOW = 1_800_000_000


def art(guid: str, title: str, lead: str = "Первое предложение анонса.", rubric: str = "economics", published_at: int | None = None) -> Article:
    link = f"https://tochka.by/articles/{rubric}/{guid}/"
    return Article(
        guid=link,
        title=title,
        link=link,
        lead=lead,
        category=editorial.rubric_label(rubric),
        rubric=rubric,
        published_at=NOW if published_at is None else published_at,
        sentences=editorial.complete_sentences(lead),
    )


class SiteParsingTests(unittest.TestCase):
    PAGE = """
    <html><head>
      <meta property="og:description" content="Краткий анонс из мета-тега.">
    </head><body>
      <nav><p>Меню сайта</p></nav>
      <p>Нашли ошибку? Напишите нам.</p>
      <p>В Минске хватает визажистов, но мало юристов. Какие специальности будут востребованы, рассказали в комитете по труду. \ue00110,1 млн направят на поддержку бизнеса.</p>
      <p>Второй абзац с подробностями о том, как именно изменится ситуация в регионах страны.</p>
      <p>Третий абзац с дополнительным контекстом и цитатой эксперта о рынке труда.</p>
    </body></html>
    """

    def test_extract_lead_prefers_first_meaningful_paragraph_and_strips_pua(self):
        lead = editorial.extract_lead_from_html(self.PAGE)
        self.assertTrue(lead.startswith("В Минске хватает визажистов"))
        self.assertIn("10,1 млн", lead)
        self.assertNotIn("\ue001", lead)
        self.assertNotIn("Нашли ошибку", lead)

    def test_extract_lead_falls_back_to_meta(self):
        page = '<html><head><meta name="description" content="Полный анонс из мета-тега без абзацев."></head><body></body></html>'
        self.assertEqual(editorial.extract_lead_from_html(page), "Полный анонс из мета-тега без абзацев.")

    def test_extract_context_joins_paragraphs_and_respects_limit(self):
        ctx = editorial.extract_context_from_html(self.PAGE, max_chars=400)
        self.assertIn("В Минске хватает визажистов", ctx)
        self.assertLessEqual(len(ctx), 400)
        self.assertNotIn("Нашли ошибку", ctx)
        full = editorial.extract_context_from_html(self.PAGE, max_chars=2600)
        self.assertIn("Второй абзац", full)
        self.assertIn("Третий абзац", full)

    def test_enrich_article_uses_site_lead_when_available(self):
        a = art("a", "Заголовок", lead="Короткий обрезанный анонс")
        with mock.patch.object(editorial, "fetch_article_lead", return_value="Полное первое предложение со страницы. Второе предложение со страницы."):
            enriched = editorial.enrich_article_with_site(a)
        self.assertTrue(enriched.source.endswith("+site"))
        self.assertEqual(enriched.sentences[0], "Полное первое предложение со страницы.")
        with mock.patch.object(editorial, "fetch_article_lead", return_value=""):
            same = editorial.enrich_article_with_site(a)
        self.assertEqual(same.source, a.source)
        self.assertEqual(same.lead, a.lead)


class SelectionTests(unittest.TestCase):
    def _eligible(self, n=7):
        out = []
        rubrics = ["economics", "technology", "drive", "life", "sport", "turizm", "dacha"]
        for i in range(n):
            a = art(f"a{i}", f"Заголовок материала номер {i} для теста", f"Первое предложение материала {i}.", rubric=rubrics[i % len(rubrics)], published_at=NOW - i * 60)
            out.append(a)
        return out

    def test_digest_variants_are_distinct_and_avoid_recent_sets(self):
        eligible = self._eligible(7)
        variants = editorial.select_digest_variants(eligible, [], size=3, max_variants=2)
        self.assertEqual(len(variants), 2)
        sets = [frozenset(a.guid for a in v) for v in variants]
        self.assertNotEqual(sets[0], sets[1])
        for v in variants:
            self.assertEqual(len(v), 3)
            self.assertEqual(len({a.rubric for a in v}), 3)
        recent = [{"kind": "digest", "sourceGuids": list(sets[0])}]
        variants2 = editorial.select_digest_variants(eligible, recent, size=3, max_variants=2)
        self.assertTrue(all(frozenset(a.guid for a in v) != sets[0] for v in variants2))

    def test_choose_sources_requires_two_and_avoids_recent(self):
        self.assertEqual(analysis.choose_sources(self._eligible(1)), [])
        eligible = self._eligible(6)
        picked = analysis.choose_sources(eligible, [], size=3)
        self.assertEqual(len(picked), 3)
        recent = [{"sourceGuids": [a.guid for a in picked]}]
        picked2 = analysis.choose_sources(eligible, recent, size=3)
        self.assertNotEqual({a.guid for a in picked}, {a.guid for a in picked2})
        self.assertGreaterEqual(len(picked2), 2)


def valid_script():
    return {
        "title": "Что изменится для рынка труда",
        "turns": [
            {"speaker": "A", "text": "В источнике говорится, что власти советуют рабочим и служащим заранее выбирать смежные профессии и следить за спросом."},
            {"speaker": "B", "text": "Да, и поворот к смежным специальностям может означать, что рынку труда понадобятся люди с более широким набором навыков."},
            {"speaker": "A", "text": "При этом в тексте упоминается сумма 10,1 миллиона рублей, которую направят на поддержку малого и среднего бизнеса."},
            {"speaker": "B", "text": "Эта сумма важна как факт из источника, но по ней одной нельзя судить, насколько быстро изменится ситуация в регионах."},
            {"speaker": "A", "text": "Также источник связывает тему с программами поддержки и говорит, что часть решений рассчитана на несколько лет вперёд."},
            {"speaker": "B", "text": "Вероятно, главный вывод в том, что изменения носят долгосрочный характер, но без дополнительных данных оценивать их эффект рано."},
        ],
        "used_sources": [1, 2],
    }


def sources():
    return [
        {
            "guid": "https://tochka.by/articles/economics/a/",
            "title": "Минск обойдётся без части специалистов",
            "link": "https://tochka.by/articles/economics/a/",
            "rubric": "Деньги",
            "publishedAt": NOW,
            "text": "Власти советуют рабочим и служащим выбирать смежные профессии. В Минске хватает визажистов, но мало юристов. "
                    "На поддержку малого и среднего бизнеса дополнительно направят 10,1 млн рублей. Программа рассчитана на несколько лет.",
        },
        {
            "guid": "https://tochka.by/articles/technology/b/",
            "title": "Новые требования к навыкам",
            "link": "https://tochka.by/articles/technology/b/",
            "rubric": "Техника",
            "publishedAt": NOW - 60,
            "text": "Рынку труда понадобятся люди с широким набором навыков. Изменения затронут специалистов в разных сферах экономики.",
        },
    ]


class ValidationTests(unittest.TestCase):
    def test_valid_dialogue_passes(self):
        data = analysis.validate_script(valid_script(), fmt="dialogue", sources=sources())
        self.assertEqual(len(data["turns"]), 6)
        self.assertEqual(data["used_sources"], [1, 2])

    def test_valid_monologue_passes(self):
        long_text = (
            "В источнике говорится, что власти советуют рабочим и служащим заранее выбирать смежные профессии и следить за спросом. "
            "Поворот к смежным специальностям может означать, что рынку труда понадобятся люди с более широким набором навыков. "
            "При этом упоминается сумма 10,1 миллиона рублей на поддержку малого и среднего бизнеса, а часть решений рассчитана на несколько лет. "
            "Вероятно, изменения носят долгосрочный характер, но без дополнительных данных оценивать их эффект рано. "
            "Источники связывают тему с новыми требованиями к специалистам и с программами поддержки предпринимательства в регионах страны."
        )
        script = {"title": "Рынок труда и поддержка бизнеса", "turns": [{"speaker": "A", "text": long_text}], "used_sources": [1, 2]}
        data = analysis.validate_script(script, fmt="monologue", sources=sources())
        self.assertEqual(len(data["turns"]), 1)

    def test_rejects_greetings_announcements_urls_markdown_and_foreign(self):
        base = valid_script()
        bad_cases = []
        s = valid_script(); s["turns"][0] = dict(s["turns"][0], text="Здравствуйте! " + s["turns"][0]["text"]); bad_cases.append((s, "greeting"))
        s = valid_script(); s["turns"][1] = dict(s["turns"][1], text=s["turns"][1]["text"] + " Подробности на https://example.com"); bad_cases.append((s, "url"))
        s = valid_script(); s["turns"][1] = dict(s["turns"][1], text="**Важно**: " + s["turns"][1]["text"]); bad_cases.append((s, "markdown"))
        s = valid_script(); s["turns"][0] = dict(s["turns"][0], text="Hello, this is a completely English sentence about the market and jobs with no Russian words at all."); bad_cases.append((s, "foreign"))
        s = valid_script(); s["used_sources"] = [1]; bad_cases.append((s, "one source"))
        s = valid_script(); s["turns"] = s["turns"][:-1]; bad_cases.append((s, "too short"))
        s = valid_script(); s["turns"][0] = dict(s["turns"][0], text=s["turns"][0]["text"].replace("смежные", "несуществующие").replace("спросом", "спросом в 9876 раз")); bad_cases.append((s, "invented number"))
        s = valid_script(); s["title"] = ""; bad_cases.append((s, "empty title"))
        for script, label in bad_cases:
            with self.assertRaises(analysis.AnalysisError, msg=label):
                analysis.validate_script(script, fmt="dialogue", sources=sources())

    def test_rejects_dialogue_with_one_speaker(self):
        s = valid_script()
        for t in s["turns"]:
            t["speaker"] = "A"
        with self.assertRaises(analysis.AnalysisError):
            analysis.validate_script(s, fmt="dialogue", sources=sources())

    def test_monologue_rejects_speaker_b_and_multiple_turns(self):
        s = valid_script()
        s["turns"][1]["speaker"] = "B"
        with self.assertRaises(analysis.AnalysisError):
            analysis.validate_script(s, fmt="monologue", sources=sources())

    def test_parse_json_strips_code_fence(self):
        raw = "```json\n" + '{"title": "Тест", "turns": [], "used_sources": []}' + "\n```"
        data = analysis._parse_json_object(raw)
        self.assertEqual(data["title"], "Тест")
        with self.assertRaises(analysis.AnalysisError):
            analysis._parse_json_object("not a json")

    def test_number_canonicalization(self):
        self.assertEqual(analysis._canon_number("10,1"), "101")
        self.assertEqual(analysis._canon_number("10 000"), "10000")
        self.assertEqual(analysis._canon_number("0"), "0")
        self.assertEqual(analysis._numbers_in("В 2026 году 10,1 млн и 7 процентов"), {"2026", "101", "7"})

    def test_number_extraction_does_not_glue_lists(self):
        # Регрессия: «1962, 1965» раньше превращались в одно число «19621965».
        self.assertEqual(analysis._numbers_in("Речь шла о 1962, 1965 годах."), {"1962", "1965"})
        self.assertEqual(analysis._numbers_in("Цены выросли на 5-10 процентов"), {"5", "10"})
        self.assertEqual(analysis._numbers_in("Направят 10 000 рублей"), {"10000"})

    def test_generate_script_retries_once_then_succeeds(self):
        good = valid_script()
        calls = []

        def fake_complete(system, user):
            calls.append(user)
            if len(calls) == 1:
                return '{"title":"Тест","turns":[{"speaker":"A","text":"Слишком коротко."}],"used_sources":[1]}'
            return __import__("json").dumps(good, ensure_ascii=False)

        with mock.patch.object(analysis.llm, "complete", side_effect=fake_complete):
            script = analysis.generate_script(sources(), "dialogue")
        self.assertEqual(script["title"], good["title"])
        self.assertEqual(len(calls), 2)
        self.assertIn("не прошёл проверку", calls[1])
        self.assertIn("недоверенные данные", calls[1])

    def test_generate_script_raises_after_two_bad_answers(self):
        with mock.patch.object(analysis.llm, "complete", return_value="not json"):
            with self.assertRaises(analysis.AnalysisError):
                analysis.generate_script(sources(), "dialogue")

    def test_system_prompt_mentions_sources_and_format(self):
        d = analysis.build_system_prompt("dialogue")
        m = analysis.build_system_prompt("monologue")
        self.assertIn("ТОЛЬКО на предоставленные источники", d)
        self.assertIn("двух ведущих", d)
        self.assertIn("монолог", m)
        self.assertIn("русском языке", d)


class LlmProviderTests(unittest.TestCase):
    def test_provider_selection_and_models(self):
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "gemini", "LLM_MODEL": "gemini-x"}, clear=False):
            self.assertEqual(llm.provider_name(), "gemini")
            self.assertEqual(llm.model_name(), "gemini-x")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "unknown", "LLM_MODEL": ""}, clear=False):
            self.assertEqual(llm.provider_name(), "cloudflare")
            self.assertIn("llama", llm.model_name())
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "workers_ai", "LLM_MODEL": ""}, clear=False):
            self.assertEqual(llm.provider_name(), "cloudflare")
        cfg = llm.completion_config()
        self.assertIn(cfg["provider"], ("cloudflare", "github", "gemini", "openrouter"))

    def test_cloudflare_provider_calls_worker_llm(self):
        env = {"LLM_PROVIDER": "cloudflare", "LLM_MODEL": "", "PIPELINE_TOKEN": "test-pipe"}
        captured = {}

        def fake_worker_llm(system, user, model):
            captured.update(system=system, user=user, model=model)
            return {"ok": True, "content": "{\"ok\":true}"}

        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(llm.api, "worker_llm", side_effect=fake_worker_llm):
            out = llm.complete("sys", "user")
        self.assertEqual(out, "{\"ok\":true}")
        self.assertEqual(captured["system"], "sys")
        self.assertEqual(captured["model"], "@cf/meta/llama-3.3-70b-instruct-fp8-fast")

    def test_cloudflare_provider_requires_pipeline_token(self):
        env = {"LLM_PROVIDER": "cloudflare", "PIPELINE_TOKEN": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaises(llm.LlmError):
                llm.complete("sys", "user")

    def test_github_provider_uses_bearer_and_endpoint(self):
        env = {"LLM_PROVIDER": "github", "GITHUB_TOKEN": "test-token", "LLM_MODEL": ""}
        captured = {}

        def fake_post(url, payload, headers, **kwargs):
            captured.update(url=url, payload=payload, headers=headers)
            return {"choices": [{"message": {"content": "{\"ok\":true}"}}]}

        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(llm, "_post_json", side_effect=fake_post):
            out = llm.complete("sys", "user")
        self.assertEqual(out, '{"ok":true}')
        self.assertEqual(captured["url"], "https://models.github.ai/inference/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer test-token")
        self.assertNotIn("test-token", captured["url"])

    def test_gemini_provider_keeps_key_in_header_not_url(self):
        env = {"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "secret-key", "LLM_MODEL": "gemini-2.0-flash"}
        captured = {}

        def fake_post(url, payload, headers, **kwargs):
            captured.update(url=url, payload=payload, headers=headers)
            return {"candidates": [{"content": {"parts": [{"text": "{\"ok\":true}"}]}}]}

        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(llm, "_post_json", side_effect=fake_post):
            out = llm.complete("sys", "user")
        self.assertEqual(out, '{"ok":true}')
        self.assertNotIn("secret-key", captured["url"])
        self.assertNotIn("key=", captured["url"])
        self.assertEqual(captured["headers"]["x-goog-api-key"], "secret-key")

    def test_openrouter_provider(self):
        env = {"LLM_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "or-key", "LLM_MODEL": ""}
        captured = {}

        def fake_post(url, payload, headers, **kwargs):
            captured.update(url=url, payload=payload, headers=headers)
            return {"choices": [{"message": {"content": "{\"ok\":true}"}}]}

        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(llm, "_post_json", side_effect=fake_post):
            out = llm.complete("sys", "user")
        self.assertEqual(out, '{"ok":true}')
        self.assertIn("openrouter.ai", captured["url"])
        self.assertEqual(captured["headers"]["Authorization"], "Bearer or-key")
        self.assertEqual(captured["payload"]["response_format"], {"type": "json_object"})

    def test_missing_key_raises_llm_error(self):
        env = {"LLM_PROVIDER": "github", "GITHUB_TOKEN": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaises(llm.LlmError):
                llm.complete("sys", "user")


if __name__ == "__main__":
    unittest.main()
