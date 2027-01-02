"""Model prices that update themselves (ai_prices), without any network."""
import json
import os
import tempfile
import unittest
from unittest import mock

import ai_prices as P
import engine as E
import strings


def _catalogue(**extra):
    rows = {f"filler-{i}": {"litellm_provider": "openai", "mode": "chat",
                            "input_cost_per_token": 1e-6, "output_cost_per_token": 2e-6}
            for i in range(P._MIN_MODELS)}
    rows.update(extra)
    return rows


def _row(provider, cost_in, cost_out, **kw):
    return {"litellm_provider": provider, "mode": "chat",
            "input_cost_per_token": cost_in, "output_cost_per_token": cost_out, **kw}


class PricesCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for p in (mock.patch.object(P, "_path", lambda: os.path.join(self.dir.name, "ai_prices.json")),
                  mock.patch.object(P, "_DATA", None), mock.patch.object(P, "_LAST_TRY", 0.0)):
            p.start()
            self.addCleanup(p.stop)

    def refresh(self, litellm, openrouter=None, max_age=0, etag="e1"):
        """One refresh against fixed answers; an Exception stands for a failure."""
        self.asked = []

        def download(url, tag=""):
            self.asked.append((url, tag))
            answer = litellm if url == P.LITELLM_URL else (openrouter or {"data": []})
            if isinstance(answer, Exception):
                raise answer
            return answer, etag
        P._LAST_TRY = 0.0
        with mock.patch.object(P, "_download", download):
            return P.refresh(E.PRICING, max_age)


class Refresh(PricesCase):
    def test_a_new_model_gets_its_price_and_keeps_it_after_a_restart(self):
        self.assertIsNone(E.price_for("openai", "gpt-9-new"))
        self.assertTrue(self.refresh(_catalogue(**{"gpt-9-new": _row("openai", 3e-6, 9e-6)})))
        P._DATA = None      # a restart: read from the file
        self.assertEqual(E.price_for("openai", "gpt-9-new"), {"in": 3.0, "out": 9.0})
        self.assertEqual(E.price_for("openai", "GPT-9-new-2027-03-01"), {"in": 3.0, "out": 9.0})
        self.assertTrue(P.last_checked())

    def test_a_price_change_leaves_older_usage_alone(self):
        self.refresh(_catalogue(**{"gemini/gemini-3.8-flash": _row("gemini", 1.5e-6, 7.5e-6)}))
        self.assertEqual(E.price_for("gemini", "gemini-3.8-flash"), {"in": 1.5, "out": 7.5})
        self.assertEqual(E.price_for("gemini", "gemini-3.8-flash", "2026-12-20"), {"in": 0.75, "out": 3.75})
        with mock.patch.dict(P._DATA["changes"][0], until="2026-12-25"):
            self.refresh(_catalogue(**{"gemini/gemini-3.8-flash": _row("gemini", 2e-6, 8e-6)}))
            days = {"2026-12-24": 0.75, "2026-12-25": 1.5, "9999-01-01": 2.0}
            self.assertEqual({d: E.price_for("gemini", "gemini-3.8-flash", d)["in"] for d in days}, days)

    def test_a_dropped_model_keeps_its_last_price(self):
        self.refresh(_catalogue(**{"gpt-9-new": _row("openai", 3e-6, 9e-6)}))
        self.refresh(_catalogue())
        self.assertEqual(E.price_for("openai", "gpt-9-new"), {"in": 3.0, "out": 9.0})

    def test_a_failed_or_broken_download_changes_nothing(self):
        self.refresh(_catalogue(**{"gpt-9-new": _row("openai", 3e-6, 9e-6)}))
        before = json.dumps(P._DATA)
        for bad in (OSError("offline"), {"gpt-9-new": _row("openai", 1e-6, 1e-6)}, [], {}):
            self.assertFalse(self.refresh(bad))
            self.assertEqual(json.dumps(P._DATA), before)

    def test_it_asks_once_a_day_and_sends_the_version_it_has(self):
        self.refresh(_catalogue())
        self.assertFalse(self.refresh(_catalogue(), max_age=P.DAY))
        self.assertEqual(self.asked, [])
        self.assertFalse(self.refresh(None))    # None: unchanged since last time
        self.assertEqual(self.asked[0], (P.LITELLM_URL, "e1"))

    def test_a_damaged_file_is_ignored(self):
        for text in ("{", "[]", '{"prices": {"openai": 3}, "changes": []}'):
            with open(P._path(), "w") as f:
                f.write(text)
            P._DATA = None
            self.assertIsNone(E.price_for("openai", "gpt-9-new"))


class Parsing(unittest.TestCase):
    def test_litellm_rows(self):
        found = P.parse_litellm({
            "dashscope/qwen-plus": {"litellm_provider": "dashscope", "mode": "chat", "tiered_pricing": [
                {"input_cost_per_token": 4e-7, "output_cost_per_token": 1.2e-6},
                {"input_cost_per_token": 1.2e-6, "output_cost_per_token": 3.6e-6}]},
            "groq/openai/gpt-oss-20b": _row("groq", 1e-7, 5e-7),
            "zai/glm-4.5-flash": _row("zai", 0, 0),
            "groq/no-price-yet": _row("groq", 0, 0),
            "openai/broken": _row("openai", 5, 5),
            "text-embedding": {**_row("openai", 1e-7, 0), "mode": "embedding"},
            "bedrock/claude": _row("bedrock", 1e-6, 1e-6),
            "odd": "text"})
        self.assertEqual(found, {"qwen": {"qwen-plus": [0.4, 1.2]},
                                 "groq": {"openai/gpt-oss-20b": [0.1, 0.5]},
                                 "glm": {"glm-4.5-flash": [0.0, 0.0]}})

    def test_openrouter_rows(self):
        self.assertEqual(P.parse_openrouter({"data": [
            {"id": "z-ai/GLM-5", "pricing": {"prompt": "0.0000025", "completion": "0.00001"}},
            {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
            {"id": "x/no-pricing"}]}), {"z-ai/glm-5": [2.5, 10.0]})


class Report(PricesCase):
    ROW = {"date": "2027-01-05", "user": "a@b.c", "provider": "openai", "model": "gpt-9-new",
           "module": "Other", "calls": 4, "input_tokens": 1_000_000, "output_tokens": 0}

    def test_costs_appear_once_the_price_is_known(self):
        before = E.usage_costs([self.ROW])
        self.assertEqual((before["unpriced_calls"], before["unpriced_models"]), (4, ["gpt-9-new"]))
        self.assertIn("gpt-9-new", E._unpriced_note(before))
        self.refresh(_catalogue(**{"gpt-9-new": _row("openai", 3e-6, 9e-6)}))
        after = E.usage_costs(before["rows"])
        self.assertEqual((after["unpriced_calls"], after["totals"]["cost_usd"]), (0, 3.0))

    def test_the_screen_redoes_the_costs_without_a_second_fetch(self):
        import ai_usage_screen as S
        report = {"start": "x", **E.usage_costs([self.ROW])}
        app = mock.Mock(_usage_report=report, active="ai_usage")

        def arrive(_max_age):
            self.refresh(_catalogue(**{"gpt-9-new": _row("openai", 3e-6, 9e-6)}))
            return True
        with mock.patch.object(E, "refresh_prices", arrive):
            S._update_prices(app, report)
        self.assertEqual(app._usage_report["totals"]["cost_usd"], 3.0)
        self.assertEqual(app._usage_report["start"], "x")

    def test_texts_in_every_language(self):
        prev = strings.UI_LANG
        self.addCleanup(strings.set_ui_lang, prev)
        for lang in E.LANGUAGES:
            strings.set_ui_lang(lang)
            self.assertIn("gpt-9", strings.t("usage_unpriced", n=3, models="gpt-9"))
            self.assertIn("2027-01-02", strings.t("usage_prices_updated", date="2027-01-02"))
            self.assertNotEqual(strings.t("upd_note_auto_prices"), "upd_note_auto_prices")


if __name__ == "__main__":
    unittest.main()
