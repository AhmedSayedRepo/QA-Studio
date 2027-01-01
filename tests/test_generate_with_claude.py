"""Claude instead of an API key, chosen once in Settings: every question that the app
has for an AI goes through the MCP server, several at a time where that is possible."""
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import claude_run as R  # noqa: E402
import claude_writer as W  # noqa: E402
import engine as E  # noqa: E402
import strings  # noqa: E402
from test_claude_writer import ASK, Bridge  # noqa: E402

try:
    import flet as ft
    import automation
    import auto_wizard as wizard
    import main
    from test_auto_wizard import Base, _walk
except Exception:  # pragma: no cover - flet is installed on dev PCs
    wizard = None
    Base = unittest.TestCase

RULES = "Turn the case into intents.\n" + "A rule that every case shares.\n" * 40
TAIL = "\nAn example that every case shares.\nReturn ONLY the object.\n"


def compile_prompt(n):
    return "%sTITLE: case %d%s" % (RULES, n, TAIL)


def wait_for(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(.05)
    return False


class Together(Bridge):
    def ask_all(self, w, prompts, kind="automation_compile", hide=None):
        got = {}
        threads = [threading.Thread(target=lambda p=p: got.__setitem__(p, w.ask(p, kind, stopped=lambda: self.stop, hide=hide)), daemon=True) for p in prompts]
        for t in threads:
            t.start()
            self.addCleanup(t.join, 5)
        self.addCleanup(setattr, self, "stop", True)
        return threads, got

    def test_cases_that_wait_together_go_in_one_question(self):
        prompts = [compile_prompt(n) for n in range(1, 5)]
        threads, got = self.ask_all(self.writer(), prompts)
        with mock.patch.object(W, "WAIT", 5):
            q = self.call("explore_question")
        for n in range(1, 5):
            self.assertIn("TITLE: case %d" % n, q["question"])
        self.assertEqual(q["question"].count("Turn the case into intents."), 1)         # what they share is sent once
        self.assertEqual(q["question"].count("An example that every case shares."), 1)
        order = [int(x.split("case ")[1].split()[0]) for x in q["question"].split("TITLE: ")[1:]]
        self.call("explore_answer", question_id=q["question_id"],
                  answer={str(i): {"page": "app", "intents": [n]} for i, n in enumerate(order, 1)})
        for t in threads:
            t.join(5)
        self.assertEqual({p: json.loads(r)["intents"] for p, r in got.items()}, {compile_prompt(n): [n] for n in range(1, 5)})

    def test_an_answer_that_leaves_one_out_is_refused(self):
        self.ask_all(self.writer(), [compile_prompt(1), compile_prompt(2)])
        with mock.patch.object(W, "WAIT", 5):
            q = self.call("explore_question")
        for bad in ({"1": {"intents": []}}, {"1": {"intents": []}, "2": {"steps": []}}, {"1": {"intents": []}, "2": "x"}):
            said = self.call("explore_answer", question_id=q["question_id"], answer=bad)
            self.assertIn('"2"', said)
            self.assertIn("intents", said)

    def test_different_kinds_and_very_long_ones_are_not_mixed(self):
        w = self.writer()
        self.ask_all(w, [compile_prompt(1)])
        self.ask_all(w, ["Duplicates? {}"], "dedupe_ai_clusters")
        self.ask_all(w, [compile_prompt(2) + "x" * W.MAX_TOGETHER])
        seen = set()
        for _ in range(3):
            with mock.patch.object(W, "WAIT", 5):
                q = self.call("explore_question")
            seen.add("Duplicates" in q["question"])
            self.assertLessEqual(q["question"].count("TITLE"), 1)
            key = "groups" if "Duplicates" in q["question"] else "intents"
            self.assertNotIn("isn't waiting", str(self.call("explore_answer", question_id=q["question_id"], answer={key: []})))
        self.assertEqual(seen, {True, False})

    def test_the_test_account_is_hidden_and_put_back(self):
        """A test step can spell out the account. Claude sees a stand-in, and the script still types the real one."""
        threads, got = self.ask_all(self.writer(), ["%sSTEPS: %s" % (RULES, json.dumps('Type tester and pa"ss\\1, the latesters'))],
                                    hide={'pa"ss\\1': "TEST_PASSWORD", "tester": "TEST_USER"})
        with mock.patch.object(W, "WAIT", 5):       # longer than GATHER
            q = self.call("explore_question")
        self.assertIn("Type {TEST_USER} and {TEST_PASSWORD}, the latesters", q["question"])
        self.call("explore_answer", question_id=q["question_id"], answer={"intents": [{"value": "{TEST_PASSWORD}"}, {"value": "{TEST_USER}"}]})
        threads[0].join(5)
        self.assertEqual(json.loads(list(got.values())[0])["intents"], [{"value": 'pa"ss\\1'}, {"value": "tester"}])

    def test_a_name_that_claude_makes_up_is_not_turned_into_the_password(self):
        threads, got = self.ask_all(self.writer(), [compile_prompt(1)], hide={"s3cret": "TEST_PASSWORD"})
        with mock.patch.object(W, "WAIT", 5):       # longer than GATHER
            q = self.call("explore_question")
        self.call("explore_answer", question_id=q["question_id"], answer={"intents": ["{TEST_PASSWORD}"]})
        threads[0].join(5)
        self.assertNotIn("s3cret", list(got.values())[0])

    def test_the_app_is_told_while_nobody_reads_the_question(self):
        told = []
        with mock.patch.multiple(W, UNREAD=.4, UNANSWERED=1.2):
            w = self.writer(on_idle=told.append)
            threads, _ = self.ask_all(w, [compile_prompt(1)])
            self.assertTrue(wait_for(lambda: told == [True]))
            with mock.patch.object(W, "WAIT", 5):       # longer than GATHER
                q = self.call("explore_question")
            self.assertTrue(wait_for(lambda: told == [True, False]))
            self.assertTrue(wait_for(lambda: told == [True, False, True]))        # read, then nothing: the plan's limit, a closed chat
            self.call("explore_answer", question_id=q["question_id"], answer={"intents": []})
            threads[0].join(5)
            self.assertEqual(told, [True, False, True, False])

    def test_claude_is_not_kept_asking_through_a_long_stretch(self):
        w = self.writer()
        self.assertEqual(self.call("explore_question")["status"], "working")
        with mock.patch.object(W, "LONG", -1):
            r = self.call("explore_question")
        self.assertEqual(r["status"], "later")
        self.assertIn("again", r["message"])
        self.assertIsNotNone(w)

    def test_the_end_lets_go_of_a_question_still_open(self):
        w = self.writer()
        threads, got = self.ask_all(w, [compile_prompt(1)])
        self.call("explore_question")
        w.finish("It stopped.")
        threads[0].join(3)
        self.assertEqual(list(got.values()), [None])
        self.assertEqual(self.call("explore_question"), {"status": "done", "message": "It stopped."})


class Base_(Bridge):
    def setUp(self):
        super().setUp()
        self.log, self.toasts = [], []
        self.page = types.SimpleNamespace(overlay=[], update=lambda: None)
        self.app = types.SimpleNamespace(
            creds={"ai_source": "claude"}, _auto_running=False, _auto_stop=False, _auto_result=None, auto_login_user="tester",
            auto_login_pass="Passw0rd!", _auto_logmsg=lambda m, tone="dim": self.log.append(m), ui_safe=lambda f: f(), page=self.page,
            _open_url=mock.Mock(), _copy_text_to_clipboard=mock.Mock(), _toast=self.toasts.append)
        for p in (mock.patch("claude_link.available", return_value=True), mock.patch.object(R, "LINGER", 30),
                  mock.patch.object(E, "_ai_call_once", side_effect=lambda *a, **k: ("from the key", {})), mock.patch.object(E, "record_ai_usage")):
            p.start()
            self.addCleanup(p.stop)
        self.key = E._ai_call_once
        self.addCleanup(setattr, E, "AI_ROUTE", None)
        self.addCleanup(E.clear_stop)
        E.clear_stop()
        self.route = R.install(self.app)
        self.addCleanup(self.route.close)

    def background(self, work):
        got = []

        def run():
            try:
                got.append(work())
            except BaseException as exc:        # noqa: BLE001
                got.append(exc)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        self.addCleanup(self.route.close)
        wait_for(lambda: self.route.writer or got)
        return t, got

    def reply(self, value):
        with mock.patch.object(W, "WAIT", 5):
            q = self.call("explore_question")
        self.call("explore_answer", question_id=q["question_id"], answer=value)
        return q


class Route(Base_):
    def test_every_question_goes_to_claude_when_settings_say_so(self):
        for tag, value, out in (("generate_steps", {"steps": []}, '{"steps": []}'), ("sprint_plan_complexity", {"list": []}, "[]"),
                                ("site_explore", {"cases": []}, '{"cases": []}'), (None, {"text": "hello"}, "hello")):
            t, got = self.background(lambda: E.ai_complete(ASK if tag == "site_explore" else "Ask", usage_tag=tag))
            self.reply(value)
            t.join(5)
            self.assertEqual(got, [out])
        self.assertEqual(self.key.call_count, 0)

    def test_the_key_is_used_when_settings_say_so_or_claude_cant_be_reached(self):
        self.app.creds["ai_source"] = "key"
        self.assertEqual(E.ai_complete("Ask", usage_tag="generate_steps"), "from the key")
        self.app.creds = {}                                                 # nothing chosen yet
        self.assertEqual(E.ai_complete("Ask"), "from the key")
        self.app.creds = {"ai_source": "claude"}
        with mock.patch("claude_link.available", return_value=False):       # the phone, the single-file build
            self.assertEqual(E.ai_complete("Ask"), "from the key")
        self.assertEqual(E.ai_workers(2), W.TOGETHER)
        self.app.creds = {}
        self.assertEqual(E.ai_workers(2), 2)

    def test_stop_ends_the_wait_as_a_stop(self):
        stop = []
        for ask, press in (
                (lambda: E._run_stopaware(lambda: E.ai_complete("Ask", usage_tag="generate_steps"), should_stop=lambda: bool(stop)), lambda: stop.append(1)),
                (lambda: E.ai_complete("Ask", usage_tag="automation_compile"), E.request_stop)):
            t, got = self.background(ask)
            with mock.patch.object(W, "WAIT", 5):
                self.assertEqual(self.call("explore_question")["status"], "question")
            press()
            t.join(3)
            self.assertIsInstance(got[0], E.StopRequested)
            self.assertTrue(wait_for(lambda: self.call("explore_question")["status"] == "working"))      # Claude isn't left with it
        # The stop of an earlier run doesn't count for a later question.
        t, got = self.background(lambda: E.ai_complete("Ask", usage_tag="sprint_plan_complexity"))
        self.reply({"list": [1]})
        t.join(5)
        self.assertEqual(got, ["[1]"])

    def test_two_things_at_once_share_one_talk(self):
        a, got_a = self.background(lambda: E.ai_complete("Explore. " + ASK, usage_tag="site_explore"))
        b, got_b = self.background(lambda: E.ai_complete("Sprint", usage_tag="sprint_plan_complexity"))
        for _ in range(2):
            with mock.patch.object(W, "WAIT", 5):
                q = self.call("explore_question")
            self.call("explore_answer", question_id=q["question_id"], answer={"cases": []} if "Explore" in q["question"] else {"list": []})
        a.join(5), b.join(5)
        self.assertEqual((got_a, got_b), (['{"cases": []}'], ["[]"]))

    def test_the_talk_ends_a_while_after_the_last_question(self):
        for linger in (30, .2):                 # not one short limit for both: a slow PC needs over a second to look
            with mock.patch.object(R, "LINGER", linger):
                t, _ = self.background(lambda: E.ai_complete("Sprint", usage_tag="sprint_plan_complexity"))
                self.reply({"list": []})
                t.join(5)
            if linger == 30:
                self.assertEqual(self.call("explore_question")["status"], "working")
        with mock.patch.object(R, "LINGER", .2):
            self.assertTrue(wait_for(lambda: self.call("explore_question")["status"] == "done"))
        t, got = self.background(lambda: E.ai_complete("Again", usage_tag="sprint_plan_complexity"))        # and starts again
        self.reply({"list": []})
        t.join(5)
        self.assertEqual(got, ["[]"])

    def test_work_that_will_ask_later_keeps_claude_waiting(self):
        """A Performance run: its question comes at the end, after an earlier one had ended."""
        with mock.patch.object(R, "LINGER", .2):
            with R.later(self.app):
                self.assertEqual(self.call("explore_question")["status"], "working")
                t, _ = self.background(lambda: E.ai_complete("Explain", usage_tag="perf_explain"))
                self.reply({"summary": "Fine"})
                t.join(5)
                time.sleep(.6)
                self.assertEqual(self.call("explore_question")["status"], "working")
                self.assertIsNone(self.route.box)
            self.assertTrue(wait_for(lambda: self.call("explore_question")["status"] == "done"))

    def test_with_a_key_later_work_leaves_no_trace_for_claude(self):
        self.app.creds["ai_source"] = "key"
        with R.later(self.app):
            self.assertIsNone(self.route.writer)

    def test_a_run_keeps_the_talk_open_to_its_end_and_says_how_it_went(self):
        for result, word in ((("generated", "2"), "ready"), (("blocked", "3"), "verified"), (("failed", "No disk"), "No disk"),
                             (("stopped", ""), "stopped"), (("nothing", ""), "Nothing"), (None, "QA Studio")):
            def work():
                self.assertEqual(self.call("explore_question")["status"], "working")
                self.app._auto_result = result
            R.around(self.app, work)()
            self.assertIn(word, self.call("explore_question")["message"])
        self.app._auto_result = None

        def broken():
            raise RuntimeError("x")
        self.assertRaises(RuntimeError, R.around(self.app, broken))
        self.assertEqual(self.call("explore_question")["status"], "done")

    def test_with_a_key_a_run_leaves_no_trace_for_claude(self):
        self.app.creds = {}
        R.around(self.app, lambda: None)()
        self.assertIn("isn't waiting", self.call("explore_question"))

    def test_the_message_to_send_shows_on_any_screen_while_a_question_waits(self):
        with mock.patch.multiple(W, UNREAD=.3):
            t, got = self.background(lambda: E.ai_complete("Ask", usage_tag="sprint_plan_complexity"))
            self.assertTrue(wait_for(lambda: self.page.overlay))
            box = self.page.overlay[0]
            words = [getattr(c, "value", None) for c in _walk(box, [])]
            self.assertIn(strings.t("cg_message"), words)
            self.reply({"list": []})
            t.join(5)
            self.assertEqual(self.page.overlay, [])

    def test_it_says_how_to_get_the_message_back(self):
        """Claude forgets the filled-in message when its new chat is left before sending."""
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)
        for lang in ("en", "ar", "fr", "tr", "es", "de", "nl"):
            strings.set_ui_lang(lang)
            self.assertEqual(strings.t("cg_send").count(strings.t("sx_claude_open")), 2, lang)
            self.assertIn("Enter", strings.t("cg_send"))

    def test_the_user_can_go_on_without_an_answer(self):
        """The sprint plan then uses its own estimate. A run has its Stop button instead."""
        with mock.patch.multiple(W, UNREAD=.3):
            t, got = self.background(lambda: E.ai_complete("Ask", usage_tag="sprint_plan_complexity"))
            self.assertTrue(wait_for(lambda: self.page.overlay))
            self.skip_button().on_click(None)
            t.join(5)
            self.assertIsInstance(got[0], RuntimeError)
            self.assertNotIsInstance(got[0], E.StopRequested)
            self.assertEqual(self.page.overlay, [])
            self.assertRaises(RuntimeError, E.ai_complete, "The next chunk", usage_tag="sprint_plan_complexity")
            R.begin(self.app)
            t, got = self.background(lambda: E.ai_complete("Ask", usage_tag="generate_steps"))
            self.assertTrue(wait_for(lambda: self.page.overlay))
            self.assertIsNone(self.skip_button())
            self.assertTrue(got == [])
            R.finish(self.app, "over")

    def skip_button(self):
        return next((c for c in _walk(self.page.overlay[0], []) if getattr(c, "on_click", None) and
                     strings.t("cg_skip") in [getattr(c, "content", None)] + [getattr(x, "value", None) for x in _walk(c, [])]), None)

    def test_several_cases_are_compiled_in_one_go(self):
        """The real compile step of Generate, with the real prompts."""
        cases = [{"id": n, "title": "Case %d" % n, "steps": [{"action": "Click Save%d" % n, "expected": "Saved is shown"}]} for n in range(1, 5)]
        t, out = self.background(lambda: E.validate_and_sequence_suite(
            [{"story": {"id": 1, "title": "S", "criteria": "c"}, "test_cases": cases}], should_stop=lambda: False))
        asked = 0
        with mock.patch.object(W, "WAIT", 3):
            q = self.call("explore_question")
            while t.is_alive() and q["status"] == "question":
                asked += 1
                titles = [x.split("\n")[0] for x in q["question"].split("TEST CASE TITLE: ")[1:]]
                one = [{"page": "app", "intents": [{"role": "action", "verb": "click", "target": x, "keywords": [x], "kind": "button",
                                                    "value": "", "check": "", "expected": "", "from_steps": [1]}]} for x in titles]
                q = self.call("explore_answer", question_id=q["question_id"],
                              answer={str(i): a for i, a in enumerate(one, 1)} if len(one) > 1 else one[0])
        t.join(5)
        self.assertEqual(asked, 1)
        got = {c["title"]: c["intents"][0]["target"] for c in out[0][0]["cases"] if not c.get("synthetic_login")}
        self.assertEqual(got, {"Case %d" % n: "Case %d" % n for n in range(1, 5)})

    def test_a_live_inspection_asks_about_its_cases_before_the_browser_opens(self):
        """Otherwise it is one trip per case, with the browser waiting."""
        cases = [{"title": "Case %d" % n, "steps": [{"action": "Click Save%d" % n}]} for n in range(1, 4)]
        payload = [{"story": {"id": 1}, "test_cases": cases}]
        self.app.creds = {}
        self.assertEqual(E._compile_ahead(payload, print, lambda: False), {})         # with a key nothing changes
        self.app.creds = {"ai_source": "claude"}
        t, got = self.background(lambda: E._compile_ahead(payload, lambda *a: None, lambda: False))
        with mock.patch.object(W, "WAIT", 3):
            q = self.call("explore_question")
        order = [x.split("\n")[0] for x in q["question"].split("TEST CASE TITLE: ")[1:]]
        self.assertEqual(len(order), 3)
        self.call("explore_answer", question_id=q["question_id"], answer={str(i): {"intents": [
            {"role": "action", "verb": "click", "target": x, "keywords": [x], "kind": "button", "from_steps": [1]}]} for i, x in enumerate(order, 1)})
        t.join(5)
        self.assertEqual([got[0][id(c)][0]["target"] for c in cases], ["Case 1", "Case 2", "Case 3"])


class Places(Base_):
    """The real callers, each with an answer that has the shape it asks for."""

    def test_sprint_plan(self):
        import regression
        text = {"crit": "one two three four five six seven eight nine", "desc": ""}
        t, got = self.background(lambda: regression._fetch_cp_ai_complexity(self.app, {"S-1": text}))
        self.reply({"list": [{"id": "S-1", "rules": 3, "surfaces": 1, "actors": 1, "negatives": 1, "ambiguous": False}]})
        t.join(5)
        self.assertGreater(got[0]["S-1"], 0)

    def test_translation(self):
        import sprint_titles
        t, got = self.background(lambda: sprint_titles._translate_chunk(["دفع", "دخول"], "English"))
        self.reply({"list": ["Payment", "Sign in"]})
        t.join(5)
        self.assertEqual(got, [["Payment", "Sign in"]])

    def test_screenshots_of_a_story(self):
        t, got = self.background(lambda: E.describe_story_ui([{"media_type": "image/jpeg", "b64": "QUJD"}], "Pay"))
        self.reply({"text": "زر الدفع"})
        t.join(5)
        self.assertEqual(got, ["زر الدفع"])

    def test_titles_and_steps_of_a_run(self):
        t, got = self.background(lambda: E.generate_steps("Pay with a card", "Pay", "The card is charged", ""))
        q = self.call("explore_question")
        self.assertIn("steps", q["question"])
        self.call("explore_answer", question_id=q["question_id"], answer={"steps": [{"action": "Press Pay", "expected": "Paid is shown"}]})
        t.join(5)
        self.assertIn("Press Pay", str(got[0]))

    def test_the_review_of_steps_that_are_there(self):
        t, got = self.background(lambda: E.evaluate_existing_steps("Pay", "The card is charged", "<steps><step>Press Pay</step></steps>"))
        with mock.patch.object(W, "WAIT", 5):
            q = self.call("explore_question")
        self.assertNotIn("isn't", str(self.call("explore_answer", question_id=q["question_id"], answer={"adequate": True, "reason": "fine"})))
        t.join(5)
        self.assertEqual(got, [{"adequate": True, "reason": "fine"}])


@unittest.skipIf(wizard is None, "flet not importable")
class Setting(Base):
    """The choice, and the buttons that follow it."""

    def setUp(self):
        super().setUp()
        app = self.app
        self.folder_ = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder_.cleanup)
        for p in (mock.patch.object(W.store, "CRED_FILE", os.path.join(self.folder_.name, "creds.dat")),
                  mock.patch.object(W.store, "save", lambda c: self.saved.append(dict(c))),
                  mock.patch("claude_link.available", return_value=True), mock.patch.object(E, "set_credentials")):
            p.start()
            self.addCleanup(p.stop)
        self.saved = []
        app.creds.update(ai_source="claude", keys={})
        app._provider_choice, app._saved_key, app._saved_model = "anthropic", lambda n: app.creds["keys"].get(n, ""), lambda n: ""
        for name in ("_apply_saved_ai_creds", "_set_ai_source"):
            setattr(app, name, types.MethodType(getattr(main.QAStudio, name), app))
        app.auto_site_url, app._auto_live_confirm, app.connected = "https://x.example", True, False
        app._save_git_creds = app._reset_auto_retry_state = lambda: None
        app._auto_logmsg = lambda m, tone="dim": app._auto_log.append(m)
        app._auto_built, app.auto_git_token = False, ""
        self.addCleanup(setattr, E, "AI_ROUTE", None)
        self.route = R.install(app)
        self.addCleanup(self.route.close)

    def test_it_is_saved_and_a_key_that_is_missing_is_said(self):
        app = self.app
        app._disconnect = mock.Mock()
        app._set_ai_source("claude")
        self.assertEqual(self.saved[-1]["ai_source"], "claude")
        self.assertEqual(app.toasts, [])
        app.connected = True
        app._set_ai_source("key")
        self.assertEqual(self.saved[-1]["ai_source"], "key")
        self.assertEqual(app.toasts, [strings.t("main_api_key_required_provider")])
        app._disconnect.assert_called_once()                # it was connected without a key

    def test_no_screen_asks_for_a_key(self):
        self.assertTrue(self.app._apply_saved_ai_creds())
        self.app.creds["ai_source"] = "key"
        self.assertFalse(self.app._apply_saved_ai_creds())

    def test_writing_the_cases_uses_claude_and_ends_the_talk(self):
        self.app.connected = True
        st = self.build()
        wizard.go(self.app, 3)
        seen = []
        with mock.patch.object(wizard.backend_setup, "generation_ops",
                               return_value=types.SimpleNamespace(fetch_stories=lambda ids: seen.append(self.route.writer) or [])), \
                mock.patch.object(wizard.ai_source, "cases_for_stories", return_value={}), \
                mock.patch("automation.refresh_run_ui", return_value=True):
            self.click(st["ui"]["footer"], strings.t("wz_write")).on_click(None)
            self.app.started[-1]()
        self.assertIsNotNone(seen[0])
        self.assertIsNone(self.route.writer)

    def generate(self):
        app = self.app
        app.__dict__.update(lang="en", auto_source_mode="file", auto_test_case_file="/none/cases.csv", _auto_paused=False,
                            _auto_push_counts=lambda: None, _auto_project_dir=lambda: self.folder, render=lambda: None)
        with mock.patch.object(main.platform_caps, "automation_is_remote", return_value=False), \
                mock.patch.object(main.automation, "refresh_run_ui", return_value=True):
            main.QAStudio._start_automation(app)
            return list(app.started)

    def test_generate_runs_without_a_key_and_lets_go_when_it_fails(self):
        run = self.generate()[-1]
        self.assertIn(strings.t("cg_begin"), self.app._auto_log)
        with mock.patch.object(main.automation, "refresh_run_ui", return_value=True):
            run()                                       # the file isn't there
        self.assertEqual(self.app._auto_result[0], "failed")
        self.assertIsNone(self.route.writer)
        self.assertEqual(W.question()["status"], "done")

    def test_generate_with_the_key_is_as_before(self):
        self.app.creds["ai_source"] = "key"
        self.assertEqual(self.generate(), [])
        self.assertEqual(self.app.toasts, [strings.t("main_api_key_required_provider")])

    def connect(self):
        app = self.app
        app.creds.update(backend="jira_zephyr", pat="", gmail="", org="")
        app._field_or_saved = lambda f, saved: saved
        app._cred_slot = lambda n: n
        app._err, app._set_connect_loading, app._set_connect_status = app.toasts.append, lambda on: None, lambda s: None
        with mock.patch.object(main.backend_setup, "validate_for_connect", return_value=(True, "")), \
                mock.patch.object(main.backend_setup, "is_azure", return_value=False), \
                mock.patch.object(E, "validate_api_key", side_effect=AssertionError("the key was checked")) as check:
            main.QAStudio._connect(app)
            n = len(app.started)
            if n:
                try:
                    app.started[-1]()
                except Exception:       # noqa: BLE001 - only how far it gets with the key matters
                    pass
            return n, check.call_count

    def test_connect_needs_no_key(self):
        self.assertEqual(self.connect(), (1, 0))
        self.assertNotIn(strings.t("main_api_key_required_provider"), self.app.toasts)

    def test_connect_with_a_key_still_checks_it(self):
        self.app.creds["ai_source"] = "key"
        self.assertEqual(self.connect()[0], 0)
        self.app.creds["keys"]["anthropic"] = "k"
        self.assertEqual(self.connect(), (1, 1))

    def test_the_run_goes_through_claude_too(self):
        seen = []
        app = self.app
        app.__dict__.update(story_ids=[1], plan_id=1, tool="titles", emails="", existing_mode="", last_report=None, render=lambda: None,
                            _run_on_ai_error=None, _run_gate=None, _run_log_ui_lock=None, _log_lines=[], stop_flag=False)
        for name in ("_set_run_active", "_start_meta_ticker", "_refresh_run", "_add_run_to_zephyr_cycle", "_refresh_story_cards"):
            setattr(app, name, lambda *a, **k: None)
        with mock.patch.object(E, "run_titles", lambda *a, **k: seen.append(self.route.writer)), mock.patch.object(main.backend_setup, "generation_ops", return_value=None):
            main.QAStudio._launch_run(app, None)
            try:
                app.started[-1]()
            except Exception:           # noqa: BLE001 - what comes after the run isn't set up here
                pass
        self.assertIsNotNone(seen[0])
        self.assertIsNone(self.route.writer)
        self.assertEqual(W.question()["status"], "done")


class Words(unittest.TestCase):
    KEYS = ("cg_send", "cg_message", "cg_begin", "cg_wait", "cg_seen", "cg_skip", "cg_skipped", "cg_setup", "cg_hint",
            "set_ai", "set_ai_desc", "set_ai_key", "set_ai_claude")

    def test_every_language_has_them(self):
        for lang in ("en", "ar", "fr", "tr", "es", "de", "nl"):
            for key in self.KEYS:
                self.assertTrue(strings._STRINGS[lang].get(key), (lang, key))
            self.assertIn("explore_question", strings._STRINGS[lang]["cg_message"])


if __name__ == "__main__":
    unittest.main()
