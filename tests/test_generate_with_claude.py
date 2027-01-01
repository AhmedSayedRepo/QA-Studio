"""Generate with Claude instead of an AI key: the Automation run's AI questions
go through the MCP server, several at a time, and the key way stays as it is."""
import json
import os
import sys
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
from test_claude_writer import Bridge  # noqa: E402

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
    def ask_all(self, w, prompts, kind="automation_compile"):
        got = {}
        threads = [threading.Thread(target=lambda p=p: got.__setitem__(p, w.ask(p, kind)), daemon=True) for p in prompts]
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
        w = W.Writer(lambda: self.stop, hide={'pa"ss\\1': "TEST_PASSWORD", "tester": "TEST_USER"})
        self.addCleanup(w.finish, "")
        threads, got = self.ask_all(w, ["%sSTEPS: %s" % (RULES, json.dumps('Type tester and pa"ss\\1, the latesters'))])
        q = self.call("explore_question")
        self.assertIn("Type {TEST_USER} and {TEST_PASSWORD}, the latesters", q["question"])
        self.call("explore_answer", question_id=q["question_id"], answer={"intents": [{"value": "{TEST_PASSWORD}"}, {"value": "{TEST_USER}"}]})
        threads[0].join(5)
        self.assertEqual(json.loads(list(got.values())[0])["intents"], [{"value": 'pa"ss\\1'}, {"value": "tester"}])

    def test_the_app_is_told_while_nobody_reads_the_question(self):
        told = []
        with mock.patch.multiple(W, UNREAD=.4, UNANSWERED=1.2):
            w = self.writer(on_idle=told.append)
            threads, _ = self.ask_all(w, [compile_prompt(1)])
            self.assertTrue(wait_for(lambda: told == [True]))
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

    def test_one_at_a_time(self):
        w = self.writer()
        self.assertTrue(W.busy())
        self.assertRaises(W.Busy, W.Writer, lambda: False)
        w.finish("x")
        self.assertFalse(W.busy())

    def test_the_end_lets_go_of_a_question_still_open(self):
        w = self.writer()
        threads, got = self.ask_all(w, [compile_prompt(1)])
        self.call("explore_question")
        w.finish("It stopped.")
        threads[0].join(3)
        self.assertEqual(list(got.values()), ["{}"])
        self.assertEqual(self.call("explore_question"), {"status": "done", "message": "It stopped."})


class Route(Bridge):
    def setUp(self):
        super().setUp()
        self.log = []
        self.app = types.SimpleNamespace(_auto_stop=False, _auto_result=None, auto_login_user="tester", auto_login_pass="Passw0rd!",
                                         _auto_logmsg=lambda m, tone="dim": self.log.append(m), ui_safe=lambda f: f(), active="setup")
        self.addCleanup(setattr, E, "AI_ROUTE", None)
        self.addCleanup(lambda: R.finish(self.app))
        self.addCleanup(setattr, self.app, "_auto_stop", True)

    def test_only_the_runs_own_questions_go_to_claude(self):
        R.start(self.app)
        with mock.patch.object(E, "_ai_call_once", return_value=("from the key", {})) as key, mock.patch.object(E, "record_ai_usage"):
            self.assertEqual(E.ai_complete("Sprint", usage_tag="sprint_plan_complexity"), "from the key")
            self.assertEqual(E.ai_complete("Picture", images=["x"], usage_tag="automation_compile"), "from the key")
            self.assertEqual(key.call_count, 2)
            got = []
            t = threading.Thread(target=lambda: got.append(E.ai_complete("Compile", usage_tag="automation_compile")), daemon=True)
            t.start()
            q = self.call("explore_question")
            self.call("explore_answer", question_id=q["question_id"], answer={"intents": []})
            t.join(5)
            self.assertEqual((got, key.call_count), (['{"intents": []}'], 2))
            R.finish(self.app)
            self.assertEqual(E.ai_complete("Compile", usage_tag="automation_compile"), "from the key")      # the next run uses the key

    def test_stop_ends_the_wait_as_a_stop(self):
        R.start(self.app)
        self.app._auto_stop = True
        self.assertRaises(E.StopRequested, E.ai_complete, "Compile", usage_tag="automation_compile")

    def test_claude_hears_how_it_ended(self):
        for result, word in ((("generated", "2"), "ready"), (("blocked", "3"), "verified"), (("failed", "No disk"), "No disk"),
                             (("stopped", ""), "stopped"), (("nothing", ""), "Nothing"), (None, "QA Studio")):
            R.start(self.app)
            self.app._auto_result = result
            R.finish(self.app)
            self.assertIn(word, self.call("explore_question")["message"])

    def test_the_run_ends_the_talk_also_when_it_breaks(self):
        R.start(self.app)

        def broken():
            raise RuntimeError("x")
        self.assertRaises(RuntimeError, R.around(self.app, broken))
        self.assertIsNone(E.AI_ROUTE)
        self.assertFalse(W.busy())

    def test_several_cases_are_compiled_in_one_go(self):
        """The real compile step of Generate, with the real prompts."""
        R.start(self.app)
        cases = [{"id": n, "title": "Case %d" % n, "steps": [{"action": "Click Save%d" % n, "expected": "Saved is shown"}]} for n in range(1, 5)]
        out = []
        t = threading.Thread(target=lambda: out.extend(E.validate_and_sequence_suite(
            [{"story": {"id": 1, "title": "S", "criteria": "c"}, "test_cases": cases}], should_stop=lambda: self.app._auto_stop)), daemon=True)
        t.start()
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
        got = {c["title"]: c["intents"][0]["target"] for c in out[0]["cases"] if not c.get("synthetic_login")}
        self.assertEqual(got, {"Case %d" % n: "Case %d" % n for n in range(1, 5)})

    def test_a_live_inspection_asks_about_its_cases_before_the_browser_opens(self):
        """Otherwise it is one trip per case, with the browser waiting."""
        cases = [{"title": "Case %d" % n, "steps": [{"action": "Click Save%d" % n}]} for n in range(1, 4)]
        payload = [{"story": {"id": 1}, "test_cases": cases}]
        self.assertEqual(E._compile_ahead(payload, print, lambda: False), {})         # with a key nothing changes
        R.start(self.app)
        got = []
        t = threading.Thread(target=lambda: got.append(E._compile_ahead(payload, lambda *a: None, lambda: self.app._auto_stop)), daemon=True)
        t.start()
        with mock.patch.object(W, "WAIT", 3):
            q = self.call("explore_question")
        order = [x.split("\n")[0] for x in q["question"].split("TEST CASE TITLE: ")[1:]]
        self.assertEqual(len(order), 3)
        self.call("explore_answer", question_id=q["question_id"], answer={str(i): {"intents": [
            {"role": "action", "verb": "click", "target": x, "keywords": [x], "kind": "button", "from_steps": [1]}]} for i, x in enumerate(order, 1)})
        t.join(5)
        self.assertEqual([got[0][id(c)][0]["target"] for c in cases], ["Case 1", "Case 2", "Case 3"])

    def test_every_question_of_the_run_says_what_its_answer_needs(self):
        self.assertEqual(R.TAGS, frozenset(W.NEEDS))


@unittest.skipIf(wizard is None, "flet not importable")
class Buttons(Base):
    def setUp(self):
        super().setUp()
        self.app.auto_site_url, self.app._auto_live_confirm = "https://x.example", True
        self.app.connected, self.app._apply_saved_ai_creds = False, lambda: False      # no AI key at all
        self.app._save_git_creds = self.app._reset_auto_retry_state = lambda: None
        self.app._auto_logmsg = lambda m, tone="dim": self.app._auto_log.append(m)
        self.app._auto_built, self.app.auto_git_token = False, ""
        creds = mock.patch.object(W.store, "CRED_FILE", os.path.join(self.folder, "creds.dat"))
        creds.start()
        self.addCleanup(creds.stop)
        self.addCleanup(lambda: R.finish(self.app))
        self.link = mock.patch("claude_link.available", return_value=True)
        self.link.start()
        self.addCleanup(self.link.stop)

    def has(self, control, label):
        return label in self.texts(control) or any(getattr(c, "content", None) == label for c in _walk(control, []))

    def test_writing_the_cases_uses_claude_and_ends_the_talk(self):
        self.app.connected = True
        st = self.build()
        wizard.go(self.app, 3)
        seen = []
        with mock.patch.object(wizard.backend_setup, "generation_ops",
                               return_value=types.SimpleNamespace(fetch_stories=lambda ids: seen.append(E.AI_ROUTE) or [])), \
                mock.patch.object(wizard.ai_source, "cases_for_stories", return_value={}), \
                mock.patch("automation.refresh_run_ui", return_value=True):
            self.click(st["ui"]["footer"], strings.t("cg_write")).on_click(None)
            self.assertTrue(self.app._auto_running)
            self.app.started[-1]()
        self.assertIsNotNone(seen[0])
        self.assertIsNone(E.AI_ROUTE)
        self.assertFalse(self.app._auto_running)

    def test_the_write_button_still_uses_the_key(self):
        self.app.connected = True
        st = self.build()
        wizard.go(self.app, 3)
        with mock.patch("automation.refresh_run_ui", return_value=True):
            self.click(st["ui"]["footer"], strings.t("wz_write")).on_click(None)
        self.assertTrue(self.app._auto_running)
        self.assertIsNone(E.AI_ROUTE)

    def test_generate_offers_claude_only_where_the_link_can_work(self):
        calls = []
        self.app._start_automation = lambda **kw: calls.append(kw)
        body = automation._build_action_buttons(self.app, True)
        self.click(body, strings.t("cg_start")).on_click(None)
        self.click(body, strings.t("wz_generate_scripts")).on_click(None)
        self.assertEqual(calls, [{"claude": True}, {}])
        with mock.patch("claude_link.available", return_value=False):
            self.assertFalse(self.has(automation._build_action_buttons(self.app, True), strings.t("cg_start")))
        self.app._auto_running = True
        self.assertFalse(self.has(automation._build_action_buttons(self.app, True), strings.t("cg_start")))

    def generate(self, **kw):
        app = self.app
        app.__dict__.update(lang="en", auto_source_mode="file", auto_test_case_file="/none/cases.csv", _auto_paused=False,
                            _auto_push_counts=lambda: None, _auto_project_dir=lambda: self.folder, render=lambda: None)
        with mock.patch.object(main.platform_caps, "automation_is_remote", return_value=False), \
                mock.patch.object(main.automation, "refresh_run_ui", return_value=True):
            main.QAStudio._start_automation(app, **kw)
            return list(app.started)

    def test_generate_runs_without_a_key_and_lets_go_when_it_fails(self):
        run = self.generate(claude=True)[-1]
        self.assertIsNotNone(E.AI_ROUTE)
        with mock.patch.object(main.automation, "refresh_run_ui", return_value=True):
            run()                                       # the file isn't there
        self.assertEqual(self.app._auto_result[0], "failed")
        self.assertIsNone(E.AI_ROUTE)
        self.assertFalse(W.busy())

    def test_generate_with_the_key_is_as_before(self):
        self.assertEqual(self.generate(), [])
        self.assertEqual(self.app.toasts, [strings.t("main_api_key_required_provider")])

    def test_it_waits_for_an_exploration_that_uses_claude(self):
        w = W.Writer(lambda: False)
        self.addCleanup(w.finish, "")
        self.assertEqual(self.generate(claude=True), [])
        self.assertEqual(self.app.toasts, [strings.t("cg_busy")])
        self.assertFalse(self.app._auto_running)

    def test_the_message_to_send_shows_while_a_question_waits(self):
        R.start(self.app)
        self.app._auto_running, self.app._auto_result_ctr = True, ft.Container()
        self.app._open_url = mock.Mock()
        self.app._claude_route.writer._set_idle(True)
        box = self.app._auto_result_ctr
        self.assertTrue(box.visible)
        self.assertIn(strings.t("cg_message"), self.texts(box.content))
        self.click(box, strings.t("sx_claude_open")).on_click(None)
        self.assertIn("claude://claude.ai/new?q=", self.app._open_url.call_args[0][0])
        self.app._claude_route.writer._set_idle(False)
        self.assertFalse(box.visible)
        self.app._auto_running, self.app._auto_result = False, ("generated", "2")
        automation.paint_banner(self.app)
        self.assertTrue(box.visible)
        self.assertEqual(box.height, 48)


class Words(unittest.TestCase):
    KEYS = ("cg_start", "cg_write", "cg_note", "cg_send", "cg_message", "cg_busy", "cg_begin", "cg_wait", "cg_seen")

    def test_every_language_has_them(self):
        for lang in ("en", "ar", "fr", "tr", "es", "de", "nl"):
            for key in self.KEYS:
                self.assertTrue(strings._STRINGS[lang].get(key), (lang, key))
            self.assertIn("explore_question", strings._STRINGS[lang]["cg_message"])


if __name__ == "__main__":
    unittest.main()
