# -*- coding: utf-8 -*-
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import llm, newstext

SOURCE_MAIN = (
    "Белорусский музей получил в дар работы скульптора\n"
    "Щедрый презент в канун Нового года получил Музей Марка Шагала в Витебске.\n"
    "В коллекцию передали 12 работ всемирно известного скульптора. Выставка откроется в феврале 2027 года."
)


def valid_main():
    return {
        "turns": [
            {"speaker": "A", "text": "Музей Марка Шагала в Витебске получил щедрый подарок в канун Нового года."},
            {"speaker": "B", "text": "Да, в коллекцию передали 12 работ всемирно известного скульптора."},
            {"speaker": "A", "text": "А когда зрители смогут увидеть эти работы в музее?"},
            {"speaker": "B", "text": "Выставка откроется в феврале 2027 года, так что ждать осталось недолго."},
        ]
    }


def digest_sources():
    return [
        {
            "title": "Белорусский музей получил в дар работы скульптора",
            "lead": "Щедрый презент в канун Нового года получил Музей Марка Шагала в Витебске.",
            "context": "В коллекцию передали 12 работ всемирно известного скульптора.",
        },
        {
            "title": "У БАТЭ сменился владелец",
            "lead": "Борисовский клуб переживает нелучшие времена и ищет нового инвестора.",
            "context": "Борисовский клуб переживает нелучшие времена и ищет нового инвестора.",
        },
        {
            "title": "В Минске открыли новую станцию метро",
            "lead": "Станция стала частью третьей линии метро, движение запустят в 2027 году.",
            "context": "Станция стала частью третьей линии метро, движение запустят в 2027 году.",
        },
    ]


def valid_digest():
    return {
        "items": [
            "Музей Марка Шагала в Витебске получил в дар 12 работ всемирно известного скульптора.",
            "У БАТЭ сменился владелец: борисовский клуб переживает нелучшие времена и ищет нового инвестора.",
            "В Минске открыли новую станцию метро: движение по третьей линии запустят в 2027 году.",
        ]
    }


class NumberExtractionTests(unittest.TestCase):
    def test_numbers_do_not_glue_across_commas_and_spaces(self):
        self.assertEqual(newstext.numbers_in("В 1962, 1965 годах"), {"1962", "1965"})
        self.assertEqual(newstext.numbers_in("Это 10,1 млн и 7 процентов"), {"101", "7"})
        self.assertEqual(newstext.numbers_in("Направят 10 000 рублей"), {"10000"})
        self.assertEqual(newstext.numbers_in("Цена 1 000,5 рубля"), {"10005"})
        self.assertEqual(newstext.numbers_in("Без чисел"), set())


class MainValidationTests(unittest.TestCase):
    def test_valid_dialogue_passes(self):
        data = newstext.validate_main_script(valid_main(), source_text=SOURCE_MAIN)
        self.assertEqual(len(data["turns"]), 4)
        self.assertEqual([t["speaker"] for t in data["turns"]], ["A", "B", "A", "B"])
        self.assertTrue(any("2027" in t["text"] for t in data["turns"]))

    def test_rejects_bad_turns(self):
        cases = []
        s = valid_main(); s["turns"][1]["text"] = "Да, в коллекцию передали 12 работ скульптора The Cut."; cases.append((s, "latin"))
        s = valid_main(); s["turns"][1]["text"] = "Да, в коллекцию передали 99 работ всемирно известного скульптора."; cases.append((s, "number"))
        s = valid_main(); s["turns"][0]["text"] = "Здравствуйте! " + s["turns"][0]["text"]; cases.append((s, "greeting"))
        s = valid_main(); s["turns"][2]["text"] = "Когда зрители увидят работы? Подробнее на сайте https://example.com"; cases.append((s, "url"))
        s = valid_main(); s["turns"][1]["text"] = "Да, в коллекцию передали 12 работ Пабло Пикассо."; cases.append((s, "proper noun"))
        s = valid_main(); s["turns"][1]["speaker"] = "A"; cases.append((s, "alternation"))
        s = valid_main(); s["turns"] = s["turns"][:3]; cases.append((s, "too few turns"))
        s = valid_main(); s["turns"][1]["text"] = "Да, " + " ".join(["очень"] * 55); cases.append((s, "too long"))
        s = valid_main(); s["turns"][1]["text"] = "Да, в коллекцию передали 12 работ, пишет издание Зе Кат."; cases.append((s, "attribution"))
        for script, label in cases:
            with self.assertRaises(newstext.RewriteError, msg=label):
                newstext.validate_main_script(script, source_text=SOURCE_MAIN)

    def test_parse_main_response_accepts_labeled_lines(self):
        raw = "A: Первая реплика диалога.\nB: Вторая реплика диалога.\nВедущий A: Третья реплика диалога."
        data = newstext.parse_main_response(raw)
        self.assertEqual([t["speaker"] for t in data["turns"]], ["A", "B", "A"])
        self.assertEqual(data["turns"][1]["text"], "Вторая реплика диалога.")
        with self.assertRaises(newstext.RewriteError):
            newstext.parse_main_response("Просто текст без реплик и без JSON.")

    def test_news_purpose_uses_scout_model_by_default(self):
        env = {
            "LLM_PROVIDER": "cloudflare",
            "PIPELINE_TOKEN": "test-pipe",
            "LLM_MODEL": "",
            "LLM_MODEL_CLOUDFLARE": "",
            "NEWS_LLM_MODEL": "",
            "LLM_MODEL_NEWS": "",
        }
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(llm.api, "worker_llm", return_value={"ok": True, "content": "{}"}) as mocked:
            llm.complete("sys", "user", purpose="news")
            self.assertEqual(mocked.call_args.args[2], "@cf/meta/llama-4-scout-17b-16e-instruct")
            llm.complete("sys", "user")
            self.assertEqual(mocked.call_args.args[2], "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
        with mock.patch.dict(os.environ, {**env, "NEWS_LLM_MODEL": "custom-model"}, clear=False), \
             mock.patch.object(llm.api, "worker_llm", return_value={"ok": True, "content": "{}"}) as mocked:
            llm.complete("sys", "user", purpose="news")
            self.assertEqual(mocked.call_args.args[2], "custom-model")
            self.assertEqual(llm.completion_config("news")["model"], "custom-model")

    def test_accepts_code_fence_and_retries_once(self):
        calls = []

        def fake_complete(system, user, **kwargs):
            calls.append(user)
            if len(calls) == 1:
                return '{"turns": [{"speaker": "A", "text": "Слишком коротко."}]}'
            return "```json\n" + json.dumps(valid_main(), ensure_ascii=False) + "\n```"

        with mock.patch.object(newstext.llm, "complete", side_effect=fake_complete):
            script = newstext.generate_main_script(title="Заголовок", lead="Лид", context=SOURCE_MAIN)
        self.assertEqual(len(script["turns"]), 4)
        self.assertEqual(len(calls), 2)
        self.assertIn("не прошёл проверку", calls[1])
        self.assertIn("недоверенные данные", newstext.build_main_system_prompt())

    def test_raises_after_two_bad_answers_and_propagates_llm_error(self):
        with mock.patch.object(newstext.llm, "complete", return_value="not json"):
            with self.assertRaises(newstext.RewriteError):
                newstext.generate_main_script(title="Заголовок", lead="Лид", context=SOURCE_MAIN)
        with mock.patch.object(newstext.llm, "complete", side_effect=llm.LlmError("quota")):
            with self.assertRaises(llm.LlmError):
                newstext.generate_main_script(title="Заголовок", lead="Лид", context=SOURCE_MAIN)


class DigestValidationTests(unittest.TestCase):
    def test_valid_digest_passes(self):
        items = newstext.validate_digest_items(valid_digest(), sources=digest_sources())
        self.assertEqual(len(items), 3)
        self.assertIn("2027", items[2])

    def test_rejects_bad_digest(self):
        cases = []
        s = valid_digest(); s["items"] = s["items"][:2]; cases.append((s, "count"))
        s = valid_digest(); s["items"][0] = "Музей Марка Шагала получил работы The Cut."; cases.append((s, "latin/words"))
        s = valid_digest(); s["items"][0] = "Музей Марка Шагала в Витебске получил в дар 777 работ всемирно известного скульптора."; cases.append((s, "number"))
        s = valid_digest(); s["items"][0] = "Музей Марка Шагала в Витебске получил в дар 12 работ. Подробнее — на портале Точка.бай."; cases.append((s, "outro"))
        s = valid_digest(); s["items"][1] = "У БАТЭ сменился владелец, пишет издание Зе Кат, клуб ищет инвестора."; cases.append((s, "attribution"))
        for script, label in cases:
            with self.assertRaises(newstext.RewriteError, msg=label):
                newstext.validate_digest_items(script, sources=digest_sources())

    def test_assembled_digest_has_one_outro_and_connectors(self):
        items = newstext.validate_digest_items(valid_digest(), sources=digest_sources())
        text = newstext.build_digest_text(items, key="k")
        self.assertEqual(text.count(newstext.PORTAL_OUTRO), 1)
        self.assertTrue(text.endswith(newstext.PORTAL_OUTRO))
        self.assertIn("2027", text)


class RewriterTests(unittest.TestCase):
    def test_llm_success_used_for_main_and_digest(self):
        def fake_complete(system, user, **kwargs):
            if "дайджеста" in system:
                return json.dumps(valid_digest(), ensure_ascii=False)
            return json.dumps(valid_main(), ensure_ascii=False)

        rewriter = newstext.NewsRewriter(use_llm=True)
        with mock.patch.object(newstext.llm, "complete", side_effect=fake_complete):
            turns, mode = rewriter.main_turns(title="Заголовок", lead="Лид", context=SOURCE_MAIN)
            items, dmode = rewriter.digest_items(digest_sources())
        self.assertEqual(mode, "llm")
        self.assertEqual(dmode, "llm")
        self.assertEqual(len(turns), 4)
        self.assertEqual(len(items), 3)
        self.assertEqual(rewriter.stats["llm"], 2)
        self.assertEqual(rewriter.stats["fallback"], 0)

    def test_llm_error_disables_llm_for_rest_of_run_and_uses_fallback(self):
        rewriter = newstext.NewsRewriter(use_llm=True)
        with mock.patch.object(newstext.llm, "complete", side_effect=llm.LlmError("quota exceeded")) as mocked:
            turns, mode = rewriter.main_turns(
                title="Белорусский музей получил в дар работы скульптора",
                lead="Щедрый презент в канун Нового года получил Музей Марка Шагала в Витебске.",
                context=SOURCE_MAIN,
            )
            items, dmode = rewriter.digest_items(digest_sources())
        self.assertEqual(mode, "fallback")
        self.assertEqual(dmode, "fallback")
        self.assertEqual(mocked.call_count, 1, "после LlmError LLM больше не вызывается")
        self.assertEqual(len(items), 3)
        self.assertEqual(rewriter.stats["fallback"], 2)
        self.assertTrue(any("LLM недоступен" in r for r in rewriter.stats["reasons"]))
        self.assertGreaterEqual(len(turns), 2)

    def test_llm_disabled_never_calls_provider(self):
        rewriter = newstext.NewsRewriter(use_llm=False)
        with mock.patch.object(newstext.llm, "complete", side_effect=AssertionError("must not be called")):
            turns, mode = rewriter.main_turns(title="Заголовок", lead="Первое предложение лида.", context="")
            self.assertEqual(mode, "fallback")
            self.assertGreaterEqual(len(turns), 2)

    def test_invalid_llm_answer_falls_back_without_disabling_llm(self):
        rewriter = newstext.NewsRewriter(use_llm=True)
        bad = json.dumps({"turns": [{"speaker": "A", "text": "Коротко."}]})
        calls = {"n": 0}

        def fake_complete(system, user, **kwargs):
            calls["n"] += 1
            return bad

        with mock.patch.object(newstext.llm, "complete", side_effect=fake_complete):
            turns, mode = rewriter.main_turns(title="Заголовок", lead="Первое предложение лида.", context="")
            # после отклонённого ответа LLM остаётся доступным для следующей капсулы
            self.assertTrue(rewriter.llm_available)
        self.assertEqual(mode, "fallback")
        self.assertEqual(calls["n"], 2, "две попытки на капсулу")
        self.assertEqual(rewriter.stats["fallback"], 1)


if __name__ == "__main__":
    unittest.main()
