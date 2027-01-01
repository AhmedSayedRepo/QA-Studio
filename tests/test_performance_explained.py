"""After a performance run the AI chosen in Settings says what the result means
(Ahmed's choice): on the page, in the report and in its email."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import flet as ft
    import engine as E
    import performance as P
    import strings
    from perf import explain
    from perf.models import FailureGroup, LoadProfile, RequestStat, TimePoint
    from perf.report import render_html
    from tests.test_performance_run import OneRunButton as _Run, _result, _texts, _walk
    from tests.test_generate_with_claude import Base_
except ModuleNotFoundError as ex:                      # pragma: no cover
    raise unittest.SkipTest(str(ex))

SAID = {"summary": "The site slowed down above 20 users.", "causes": ["Likely the search."], "next": ["Check /search."]}
SLOW = dict(ok=False, errors=5, per_request=[RequestStat("GET https://shop.test/search?q=x&token=abc", 50, 5, 300, 900, 10, 950)],
            failures=[FailureGroup("GET https://shop.test/u/omar@shop.test/0a1b2c3d4e5f60718293a4b5c6d7e8f9", "503", "Busy", 5)],
            timeline=[TimePoint(i, 1, 10, 0, 100 + i, 5) for i in range(60)])


def wait_for(done, secs=5):
    end = time.monotonic() + secs
    while time.monotonic() < end and not done():
        time.sleep(.01)
    return done()


class Question(unittest.TestCase):
    def test_it_has_the_numbers_and_not_the_site(self):
        text = explain.question(_result(**SLOW), LoadProfile(users=20, thresholds={"p95_ms": 50}), "Arabic")
        for part in ("Arabic", "GET /search", '"p95_ms": 900', '"users": 20', '"met": false', "overloaded"):
            self.assertIn(part, text)
        for secret in ("shop.test", "token", "abc", "omar", "0a1b2c3d"):
            self.assertNotIn(secret, text.split("DATA:")[1])
        self.assertLessEqual(text.count('"at_s"'), 24)

    def test_a_failed_try_is_not_a_load(self):
        text = explain.question(_result(**SLOW), None, "English", trial=True)
        self.assertIn("the load never started", text)
        self.assertNotIn("slowest_requests", text)

    def test_the_answer_is_checked(self):
        self.assertEqual(explain.answer(dict(SAID, more=1)), SAID)
        self.assertEqual(explain.answer({"summary": " Fine. ", "causes": "x", "next": [1, "", "a"] + ["b"] * 9}),
                         {"summary": "Fine.", "causes": [], "next": ["a", "b", "b", "b"]})
        for bad in ({}, [], {"summary": ""}, {"summary": ["x"]}):
            self.assertRaises(ValueError, explain.answer, bad)


class AfterARun(_Run):
    def setUp(self):
        super().setUp()
        self.run_.return_value = _result(**SLOW)
        self.ai = mock.Mock(return_value=json.dumps(SAID))
        p = mock.patch.object(E, "ai_complete", self.ai)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(E.set_output_lang, E.OUTPUT_LANG)

    def start(self, **values):
        app = self.app(connected=True, run_lang="en", **values)
        P._start_worker(app)
        return app

    def done(self, res, state="done"):
        self.assertTrue(wait_for(lambda: res.explanation.get("state") == state), res.explanation)

    def test_the_result_is_explained(self):
        app = self.start()
        res = app._perf_result
        self.done(res)
        self.assertFalse(app._perf_running)
        self.assertEqual(self.ai.call_count, 1)
        t = _texts(ft.Column(P._result_parts(res, app._perf_profile) + P._explained(res, None)))
        for part in [SAID["summary"]] + SAID["causes"] + SAID["next"]:
            self.assertTrue(any(part in x for x in t), part)
        for email in (False, True):
            html = render_html(res, app._perf_profile, email=email)
            self.assertIn(SAID["summary"], html)
            self.assertIn("Likely the search.", html)

    def test_claude_is_kept_waiting_while_the_test_runs(self):
        for start in (P._start_worker, lambda app: P._start_job(app, {"profile": LoadProfile()})):
            route, seen = mock.MagicMock(), []
            app = self.app(connected=True, run_lang="en", _claude_route=route)
            app._perf_running = start is P._start_worker
            with mock.patch.object(P, "_refresh_performance"), \
                    mock.patch.object(P, "_job_worker", lambda *a: seen.append((route.hold.call_count, route.release.call_count))):
                start(app)
                self.assertTrue(wait_for(lambda: route.release.called))
            self.assertEqual(seen, [(1, 0)])

    def test_the_result_does_not_wait_for_it(self):
        import threading
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.ai.side_effect = lambda *a, **k: gate.wait(5) and json.dumps(SAID)
        app = self.start()
        self.assertFalse(app._perf_running)
        self.assertIn(strings.t("pfx_ai_asking"), _texts(ft.Column(P._explained(app._perf_result, None))))
        self.assertNotIn("What the numbers mean", render_html(app._perf_result))
        gate.set()
        self.done(app._perf_result)

    def test_a_stop_pressed_elsewhere_does_not_end_it(self):
        """Signing in, and Stop in Automation, leave the stop flag of runs set."""
        self.addCleanup(E.clear_stop)
        E.request_stop()
        self.ai.side_effect = lambda *a, **k: time.sleep(.4) or json.dumps(SAID)
        self.done(self.start()._perf_result)

    def test_a_busy_provider_is_still_waited_for(self):
        self.addCleanup(E.clear_stop)
        E.request_stop()
        def slept():
            start = time.monotonic()
            E._interruptible_sleep(.3)
            return time.monotonic() - start
        self.assertLess(slept(), .1)
        self.assertGreater(E._run_stopaware(slept, own_stop=True), .25)

    def test_another_account_ends_it(self):
        import threading
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.ai.side_effect = lambda *a, **k: gate.wait(5) and json.dumps(SAID)
        app = self.start()
        res = app._perf_result
        P.forget_account(app)
        self.assertTrue(wait_for(lambda: res.explanation == {}))

    def test_a_failed_try_is_explained_too(self):
        self.trial.return_value = _result(**SLOW)
        app = self.start()
        self.done(app._perf_trial)
        self.assertIn("the load never started", self.ai.call_args[0][0])
        self.run_.assert_not_called()

    def test_arabic(self):
        self.ai.return_value = json.dumps({"summary": "الموقع بطيء.", "causes": [], "next": []})
        app = self.app(connected=True, run_lang="ar")
        P._start_worker(app)
        self.done(app._perf_result)
        self.assertIn("Write in Arabic", self.ai.call_args[0][0])
        texts = [n for n in _walk(ft.Column(P._explained(app._perf_result, None))) if getattr(n, "value", "") == "الموقع بطيء."]
        self.assertTrue(texts[0].rtl)
        self.assertRegex(render_html(app._perf_result), r"dir='rtl'[^>]*>\s*<p[^>]*>الموقع بطيء")

    def test_without_an_ai_the_run_is_as_before(self):
        app = self.app()
        P._start_worker(app)
        self.assertEqual(app._perf_result.explanation, {"state": "off"})
        self.ai.assert_not_called()
        self.assertIn(strings.t("pfx_ai_off"), _texts(ft.Column(P._explained(app._perf_result, None))))

    def test_when_it_fails_it_can_be_asked_again(self):
        self.ai.side_effect = RuntimeError("no credit")
        app = self.start()
        res, again = app._perf_result, mock.Mock()
        self.done(res, "failed")
        box = ft.Column(P._explained(res, again))
        self.assertIn("no credit", _texts(box))
        button = next(n for n in _walk(box) if getattr(n, "on_click", None))
        button.on_click(None)
        again.assert_called_once()
        self.ai.side_effect = None
        P._explain(app, res, app._perf_profile)
        self.done(res)

    def test_what_the_site_wrote_is_text_in_the_report(self):
        res = _result()
        res.explanation.update({"state": "done", "summary": "<img src=x>", "causes": ["<b>"], "next": [], "rtl": False})
        html = render_html(res)
        self.assertNotIn("<img src=x>", html)

    def test_every_language(self):
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)
        for key in ("pfx_ai_title", "pfx_ai_causes", "pfx_ai_next", "pfx_ai_asking", "pfx_ai_off", "pfx_ai_failed", "pfx_ai_again",
                    "pfx_ai_note"):
            seen = set()
            for lang in ("en", "ar", "fr", "tr", "es", "de", "nl"):
                strings.set_ui_lang(lang)
                seen.add(strings.t(key))
            self.assertEqual(len(seen), 7, key)


class ThroughClaude(Base_):
    def test_claude_explains_it(self):
        app, res = self.app, _result(**SLOW)
        app.connected, app.run_lang, app._perf_result, app._perf_log = True, "en", res, []
        with mock.patch.object(P, "_queue_performance_refresh"), mock.patch("claude_writer.WAIT", 5):
            P._explain(app, res, None)
            self.assertTrue(wait_for(lambda: self.route.writer))
            q = self.call("explore_question")
            self.assertIn("GET /search", q["question"])
            self.assertIn('"summary"', self.call("explore_answer", question_id=q["question_id"], answer={"text": "x"}))
            with mock.patch("claude_writer.WAIT", .3):
                self.call("explore_answer", question_id=q["question_id"], answer=SAID)
            self.assertTrue(wait_for(lambda: res.explanation.get("state") == "done"))
        self.key.assert_not_called()
        self.assertEqual(res.explanation["causes"], SAID["causes"])

    def test_after_a_stop_elsewhere(self):
        E.request_stop()
        self.test_claude_explains_it()

    def test_a_new_run_ends_the_question_of_the_old_one(self):
        app, res = self.app, _result(**SLOW)
        app.connected, app.run_lang, app._perf_result, app._perf_log = True, "en", res, []
        with mock.patch.object(P, "_queue_performance_refresh"), mock.patch("claude_writer.WAIT", 5):
            P._explain(app, res, None)
            self.assertTrue(wait_for(lambda: self.route.writer))
            self.call("explore_question")
            app._perf_result = None
            self.assertTrue(wait_for(lambda: self.route.asking == 0))
            self.assertTrue(wait_for(lambda: res.explanation == {}))


for _name in [n for n in dir(_Run) if n.startswith("test_")]:       # only its helpers are wanted here
    setattr(AfterARun, _name, None)
del _Run


if __name__ == "__main__":
    unittest.main()
