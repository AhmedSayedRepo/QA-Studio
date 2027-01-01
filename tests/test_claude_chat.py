"""Claude starts work from a chat: the request goes through the real server and the
real files to QA Studio's window, a stand-in app answers, and nothing happens before
the user pressed there. The tracker is a stand-in too."""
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
import backend_setup as B  # noqa: E402
import claude_chat as C  # noqa: E402
import claude_writer as W  # noqa: E402
import engine as E  # noqa: E402
import mcp_server as M  # noqa: E402
import strings  # noqa: E402
import tracker  # noqa: E402
import test_bug_report  # noqa: E402
import test_claude_writer  # noqa: E402
from test_bug_report import a_test  # noqa: E402
from test_failures_ui import walk  # noqa: E402
from tracker.fake import FakeBackend  # noqa: E402

try:
    import flet as ft
    import claude_chat_ui as U
    import claude_run
except ImportError:  # pragma: no cover - flet is installed on dev PCs
    U = None

TITLES = ["Pay with a saved card", "Pay with an expired card"]
STEPS = [{"precondition": "The cart has a pen", "action": "Press Pay", "expected": "Paid is shown"}]


class Jira(FakeBackend):
    """Stories by key, and an unknown one is left out, as Jira's adapter does."""

    def fetch_stories(self, refs):
        found = {k: s for s in self._stories.values() for k in (s.ref.id, s.ref.key)}
        return [found[r.key or r.id] for r in refs if (r.key or r.id) in found]

    def ensure_suite_for_story(self, project, plan, story):
        found = {s.ref.key: s for s in self._stories.values()}
        return super().ensure_suite_for_story(project, plan, found.get(story.ref.id, story))

    def find_suite_for_story(self, project, plan, story):
        return self._suites.get(self._suite_by_story.get("%s:%s" % (plan.ref.id, story.ref.id)))

    def update_test_case_steps(self, ref, steps):
        super().update_test_case_steps(next(c.ref for c in self._cases.values() if c.ref.key == ref.key), steps)


@unittest.skipIf(U is None, "flet not importable")
class Chat(test_claude_writer.Bridge, test_bug_report.Folder):
    def setUp(self):
        test_claude_writer.Bridge.setUp(self)
        home = self.dir
        test_bug_report.Folder.setUp(self)
        self.home, self.ran, self.opened = home, [], []
        self.tracker = Jira()
        self.project = self.tracker.fetch_projects()[0]
        sprint = self.tracker.fetch_sprints(self.project)[-1]
        self.story = self.tracker.fetch_stories_in_sprint(self.project, sprint.path)[0]
        self.sid = self.story.ref.key or self.story.ref.id
        self.plan = self.tracker.create_test_plan(self.project, "Release")
        self.creds.update(auto_local_path=self.dir, backend="jira_zephyr")
        with open(os.path.join(self.dir, "playwright.config.js"), "w") as f:
            f.write("x")
        for target, name, value in ((C, "PICKUP", 1), (tracker, "get_backend", lambda *a, **k: self.tracker),
                                    (E, "run_project_tests", self.run_tests),
                                    (E, "generate_titles", lambda *a, **k: self.titles(*a, **k)),
                                    (E, "generate_steps", lambda *a, **k: [dict(s) for s in STEPS])):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.titles = lambda title, criteria, existing_titles=None, **k: self.asked.append(existing_titles) or list(TITLES)
        self.asked, self.hold, self.caps = [], None, True
        self.app = app = types.SimpleNamespace(
            creds=self.creds, project=self.project.ref.key, connected=True, readonly=False, user={"id": "u1"}, shown=[], toasts=[],
            plan_id=self.plan.ref.id, run_lang="en", lang="en", case_style="manual", active="setup", closed=0, links=[], log=[],
            _auto_running=False, _auto_stop=True, _auto_paused=False, _auto_target="playwright", _auto_out_dir="",
            auto_ai_triage=False, page=types.SimpleNamespace(window=None, overlay=[], update=lambda: None),
            auto_login_user="", auto_login_pass="Passw0rd!", auto_otp_secret="", _auto_log=[], _dialog_depth=0)
        app._auto_project_dir = lambda: self.dir
        app.can = lambda cap: self.caps
        app._save_git_creds = app._reset_auto_retry_state = app.render = lambda: None
        app._apply_saved_ai_creds = lambda: True
        app._auto_logmsg = lambda m, tone="dim": app.log.append(m)
        app._bg = lambda fn: threading.Thread(target=fn, daemon=True).start()
        app.ui_safe = lambda fn: fn()
        app._toast = app.toasts.append
        app._open_url = app.links.append

        def show(dlg):
            app._dialog = dlg
            app.shown.append(dlg)

        def close():
            app.closed += 1
        app._show_dialog, app._close_dialog = show, close
        app._stop_automation = lambda: setattr(app, "_auto_stop", True)
        claude_run.install(app)
        self.addCleanup(setattr, E, "AI_ROUTE", None)
        self.desk = U.Desk(app)
        self.desk.start(every=.05)
        self.addCleanup(self.desk.quit)

    def run_tests(self, folder, target=None, cb=None, should_stop=None, **kw):
        self.ran.append((folder, target, kw))
        cb("   ✓ 1 Pays (2s)", "dim")
        while self.hold and not should_stop():
            time.sleep(.02)
        if should_stop():
            return {"ran": False, "code": None, "summary": "", "results": None, "failures": ()}
        self.write(a_test(), a_test(title="Fine", status="passed", error="", failed_step=None))
        return {"ran": True, "code": 1, "summary": "1 failed", "results": {"tests": []}, "failures": ()}

    def until(self, check, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return
            time.sleep(.02)
        self.fail("it didn't happen")

    def texts(self):
        return " | ".join(str(c.value) for c in walk(self.app.shown[-1]) if isinstance(c, ft.Text))

    def offers(self, label):
        return any(getattr(c, "on_click", None) and any(getattr(x, "value", None) == label for x in walk(c))
                   for c in walk(self.app.shown[-1]))

    def button(self, label):
        for c in walk(self.app.shown[-1]):
            if getattr(c, "on_click", None) and (getattr(c, "content", None) == label or any(getattr(x, "value", None) == label for x in walk(c))):
                return c
        self.fail("no button %r in %s" % (label, self.texts()))

    def press(self, key, **kw):
        self.button(strings.t(key, **kw)).on_click(None)

    def finish(self, status="done"):
        got = {}

        def there():
            got.update(self.call("check_work"))
            return got["status"] in C.ENDED
        self.until(there)
        self.assertEqual(got["status"], status, got)
        return got


class RunTests(Chat):
    def test_nothing_runs_before_the_user_allows_it(self):
        said = self.call("run_tests")
        self.assertEqual(said["status"], "waiting_for_the_user")
        self.assertIn(self.dir, self.texts())
        self.assertEqual(self.ran, [])
        self.press("ch_run_yes")
        got = self.finish()
        self.assertEqual(self.ran[0][:2], (self.dir, "playwright"))
        self.assertIs(self.ran[0][2]["open_report"], False)         # no browser comes up over the chat
        self.assertEqual(got["result"]["totals"]["failed"], 1)
        self.assertEqual(got["result"]["failed_tests"][0]["test"], "Pays")
        self.assertFalse(self.app._auto_running)

    def test_no_is_an_answer(self):
        self.call("run_tests")
        self.press("ch_no")
        self.finish("refused")
        self.assertEqual(self.ran, [])

    def test_a_second_press_does_not_run_twice(self):
        self.hold = True
        self.call("run_tests")
        yes = self.button(strings.t("ch_run_yes"))
        yes.on_click(None)
        yes.on_click(None)
        self.until(lambda: self.ran)
        self.hold = None
        self.finish()
        self.assertEqual(len(self.ran), 1)

    def test_progress_and_stop(self):
        self.hold = True
        self.call("run_tests")
        self.press("ch_run_yes")
        self.until(lambda: "1" in self.call("check_work").get("progress", ""))
        self.assertTrue(self.app._auto_running)
        self.assertIn("check_work", self.call("run_tests"))         # one thing at a time
        self.call("stop_work")
        self.finish("stopped")
        self.assertFalse(self.app._auto_running)

    def test_stop_takes_the_question_away(self):
        self.call("run_tests")
        self.assertEqual(self.call("stop_work")["status"], "stopped")
        self.assertEqual(self.app.closed, 1)
        self.press("ch_run_yes")                                    # the click that came too late
        time.sleep(.1)
        self.assertEqual(self.ran, [])

    def test_what_the_user_does_there_comes_first(self):
        self.app._run_active = True
        self.assertEqual(self.call("run_tests")["status"], "failed")
        self.app._run_active = False
        self.call("run_tests")
        self.app._auto_running = True                               # started between the question and the press
        self.press("ch_run_yes")
        self.finish("failed")
        self.assertEqual(self.ran, [])
        self.assertTrue(self.app._auto_running)                     # theirs goes on

    def test_closed_or_signed_out(self):
        self.desk.quit()
        time.sleep(.15)
        self.assertIn("open it", self.call("run_tests"))
        self.assertFalse(os.path.exists(W._path("request")))        # it doesn't run when the app opens later
        self.user = None
        self.assertIn("sign in", self.call("run_tests"))

    def test_an_old_request_is_dropped(self):
        W._write(W._path("request"), {"id": "x", "kind": "run_tests", "data": {}, "at": time.time() - 60})
        self.until(lambda: not os.path.exists(W._path("request")))
        time.sleep(.1)
        self.assertEqual(self.app.shown, [])

    def test_permissions(self):
        self.caps = False
        self.assertEqual(self.call("run_tests")["status"], "failed")
        self.user = {"id": "u1", "role": "Member", "caps": ["nav.automation", "nav.run"]}
        self.assertIn("permission", self.call("run_tests"))
        self.assertEqual(self.app.shown, [])

    def test_a_folder_without_tests(self):
        os.remove(os.path.join(self.dir, "playwright.config.js"))
        self.assertIn("Generate", self.call("run_tests")["message"])

    def test_a_failure_holds_no_key(self):
        def bad(*a, **k):
            raise RuntimeError("refused Passw0rd!")
        with mock.patch.object(E, "run_project_tests", bad):
            self.call("run_tests")
            self.press("ch_run_yes")
            got = self.finish("failed")
        self.assertIn("refused", got["message"])
        self.assertNotIn("Passw0rd!", json.dumps(got))


class Cases(Chat):
    def draft(self):
        said = self.call("generate_cases", story_ids=[self.sid])
        self.assertEqual(said["status"], "waiting_for_the_user", said)
        self.assertIn(self.story.title, self.texts())
        self.press("ch_gen_yes")
        return self.finish()["result"]

    def created(self):
        suite = self.tracker.ensure_suite_for_story(self.project, self.plan, self.story)
        return [c.title for c in self.tracker.fetch_test_cases_for_suite(self.project, self.plan, suite)]

    def test_a_draft_saves_nothing(self):
        suite = self.tracker.ensure_suite_for_story(self.project, self.plan, self.story)
        self.tracker.create_test_case(self.project, self.plan, suite, "Pay in cash")
        before = self.created()
        draft = self.draft()
        story = draft["stories"][0]
        self.assertEqual([c["title"] for c in story["cases"]], TITLES)
        self.assertEqual([c["number"] for c in story["cases"]], [1, 2])
        self.assertEqual(story["cases"][0]["steps"], STEPS)
        self.assertEqual(self.created(), before)
        self.assertEqual(sorted(self.asked[0]), sorted(before))     # the AI is told what the plan has

    def test_an_unknown_story_and_too_many(self):
        self.assertIn("NOPE-1", self.call("generate_cases", story_ids=["NOPE-1"])["message"])
        self.assertIn("5", self.call("generate_cases", story_ids=[str(n) for n in range(6)]))
        self.assertIn("list", self.call("generate_cases", story_ids="12"))

    def test_chosen_and_changed_cases_are_saved_after_a_press_each_time(self):
        self.draft()
        before = self.created()
        said = self.call("save_cases", cases=[{"number": 2, "title": "Pay with a blocked card"}])
        self.assertEqual(said["status"], "waiting_for_the_user")
        self.until(lambda: "blocked" in self.texts())
        self.assertIn("Press Pay", self.texts())
        self.assertNotIn(TITLES[0], self.texts())
        self.assertEqual(self.created(), before)
        where = B.case_store_label(self.app)
        self.until(lambda: self.offers(strings.t("ch_save_yes", n=1, where=where)))
        self.press("ch_save_yes", n=1, where=where)
        got = self.finish()
        self.assertEqual(len(got["result"]["created"]), 1)
        self.assertEqual(self.created(), before + ["Pay with a blocked card"])
        self.assertEqual(self.call("save_cases", cases=[{"number": 1}])["status"], "waiting_for_the_user")      # asks again
        self.press("ch_no")
        self.finish("refused")
        self.assertEqual(len(self.created()), len(before) + 1)

    def test_a_plan_must_be_picked(self):
        self.draft()
        self.app.plan_id = None
        self.call("save_cases", cases=[])
        where = B.case_store_label(self.app)
        box = lambda: next(c for c in walk(self.app.shown[-1]) if isinstance(c, ft.Dropdown))       # noqa: E731
        self.until(lambda: box().options)
        self.assertFalse(self.offers(strings.t("ch_save_yes", n=2, where=where)))
        box().value = str(self.plan.ref.id)
        box().on_select(types.SimpleNamespace(control=box()))
        self.press("ch_save_yes", n=2, where=where)
        self.assertEqual(len(self.finish()["result"]["created"]), 2)

    def test_what_cannot_be_saved(self):
        self.assertIn("draft", self.call("save_cases", cases=[{"number": 1}])["message"])
        self.assertIn("steps", self.call("save_cases", cases=[{"story_id": self.sid, "title": "x"}])["message"])
        self.app.readonly = True
        self.assertIn("permission", self.call("save_cases", cases=[{"story_id": self.sid, "title": "x", "steps": STEPS}])["message"])
        self.assertEqual(self.app.shown, [])

    def test_stop_keeps_the_cases_written_so_far(self):
        other = self.tracker.add_story("Second")
        self.titles = lambda title, *a, **k: (setattr(self.app, "_auto_stop", True) or ["Late"]) if title == "Second" else list(TITLES)
        self.call("generate_cases", story_ids=[self.sid, other.ref.key or other.ref.id])
        self.press("ch_gen_yes")
        got = self.finish("stopped")
        self.assertEqual(len(got["result"]["stories"][0]["cases"]), 2)

    def test_with_claude_as_the_ai_its_questions_come_to_the_same_chat(self):
        self.creds["ai_source"] = "claude"

        def ask(title, criteria, existing_titles=None, should_stop=None, **k):
            return json.loads(E.AI_ROUTE.ask("Titles?", "generate_titles", stopped=should_stop))["titles"]
        self.titles = ask
        with mock.patch("claude_link.available", lambda: True):
            self.call("generate_cases", story_ids=[self.sid])
            self.press("ch_gen_yes")
            self.until(lambda: self.call("check_work")["status"] == "working")
            self.assertIn("explore_question", self.call("check_work")["message"])
            with mock.patch.object(W, "WAIT", 5):
                q = self.call("explore_question")
            self.assertEqual(self.app.page.overlay, [])             # the chat already knows: no message to send
            self.call("explore_answer", question_id=q["question_id"], answer={"titles": ["From Claude"]})
            with mock.patch.object(W, "WAIT", 5):
                self.assertIn("check_work", self.call("explore_question")["message"])
            got = self.finish()
        self.assertEqual(got["result"]["stories"][0]["cases"][0]["title"], "From Claude")


class Bugs(Chat):
    def setUp(self):
        super().setUp()
        self.write(a_test(story="Story %s — Checkout" % self.sid))
        self.creds["backend"] = "jira_zephyr"

    def bugs(self):
        return self.tracker.find_bugs(self.project, "Pays")

    def test_the_draft_opens_and_only_the_press_files_it(self):
        said = self.call("create_bug", number=1, summary="Total is wrong", severity="High")
        self.assertEqual(said["status"], "waiting_for_the_user")
        field = next(c for c in walk(self.app.shown[-1]) if isinstance(c, ft.TextField))
        self.assertEqual(field.value, "Total is wrong")
        filed = []
        with mock.patch.object(B, "find_similar_bugs", lambda app, s: []), \
                mock.patch.object(B, "file_bug", lambda app, bug, shot=None: filed.append(bug) or {
                    "ok": True, "key": "SS-90", "url": "https://t.test/SS-90", "error": "", "notes": []}):
            self.assertEqual(filed, [])
            self.press("ft_file", where=B.story_store_label(self.app))
            got = self.finish()
        self.assertEqual((filed[0]["summary"], filed[0]["severity"], filed[0]["story_id"]), ("Total is wrong", "High", self.sid))
        self.assertEqual(got["result"]["key"], "SS-90")

    def test_closing_the_draft_files_nothing(self):
        self.call("create_bug", number=1)
        self.press("ch_no")
        self.finish("refused")

    def test_what_does_not_fit(self):
        self.assertIn("1 failed", self.call("create_bug", number=7))
        self.assertIn("severity", self.call("create_bug", number=1, severity="Huge"))


del Chat

if __name__ == "__main__":
    unittest.main()
