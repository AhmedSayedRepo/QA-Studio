"""The "Explore the site" dialog, driven through its real controls with a fake
crawl, AI and tracker. Nothing is saved without a press."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backend_setup as B  # noqa: E402
import site_explorer as X  # noqa: E402
import strings  # noqa: E402
from test_failures_ui import walk  # noqa: E402
from test_site_explorer import HOME, S, case  # noqa: E402

try:
    import flet as ft
    import site_explorer_ui as U
except Exception:  # pragma: no cover - flet is installed on dev PCs
    U = None

PAGE = {"url": S + "/", "title": "Shop", "headings": ["Welcome"], "menu": ["Orders"], "links": [], "forms": [], "buttons": []}


@unittest.skipIf(U is None, "flet not importable")
class Dialog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.explored, self.wrote = [], []
        cases = [dict(case("One", HOME), check=False), dict(case("Two", HOME), check=True)]
        site = {"pages": [PAGE], "broken": [], "timed_out": False}
        for where, name, fn in (
                (X, "explore", lambda *a, **k: self.explored.append(a) or site),
                (X, "write_cases", lambda *a, **k: {"cases": cases, "repeated": 0, "dropped": 0, "error": ""}),
                (X, "save_to_tracker", lambda ops, p, plan, story, c: self.wrote.append((plan, story, [x["title"] for x in c]))
                 or {"created": ["T-1"], "existed": 0, "failed": []}),
                (B, "generation_ops", lambda app: None), (B, "fetch_plans", lambda app, p: [{"id": 7, "name": "P"}]),
                (B, "fetch_stories_for_plan", lambda app, p: [{"id": 12, "title": "Story"}])):
            p = mock.patch.object(where, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.app = app = types.SimpleNamespace(
            auto_site_url=S, auto_login_url="", auto_login_user="demo", auto_login_pass="pw", auto_test_case_file="", creds={},
            project="P", connected=True, readonly=False, _plans=None, shown=[], toasts=[], files=[], key=True)
        app._apply_saved_ai_creds = lambda: app.key
        app._save_git_creds = app._close_dialog = lambda: None
        app._auto_project_dir = lambda: self.dir.name
        app._bg = app.ui_safe = lambda fn: fn()
        app._toast, app._show_dialog, app._set_auto_test_case_file = app.toasts.append, app.shown.append, app.files.append

    def open(self):
        U.open_explorer(self.app)

    def controls(self):
        return list(walk(self.app.shown[-1]))

    def texts(self):
        return " ".join(str(c.value) for c in self.controls() if isinstance(c, ft.Text))

    def press(self, key, **kw):
        label = strings.t(key, **kw)
        for c in self.controls():
            if getattr(c, "on_click", None) and any(isinstance(x, ft.Text) and x.value == label or x == label
                                                    for x in list(walk(c)) + [getattr(c, "content", None), getattr(c, "text", None)]):
                return c.on_click(types.SimpleNamespace(control=c))
        self.fail("no button %r" % label)

    def test_it_explores_only_when_started_and_with_an_ai_key(self):
        self.open()
        self.assertEqual(self.explored, [])
        self.app.key = False
        self.press("sx_start")
        self.assertEqual(self.explored, [])
        self.assertIn(strings.t("sx_need_ai"), self.texts())

    def test_the_ticked_cases_become_the_automation_file(self):
        self.open()
        self.press("sx_start")
        self.assertEqual(self.app.files, [])
        self.press("sx_to_file")
        self.assertEqual(X.titles_of(self.app.files[0]), ["One"])       # "Two" needs a look first

    def test_a_result_is_still_there_when_the_dialog_opens_again(self):
        self.open()
        self.press("sx_start")
        self.open()
        self.assertIn("One", self.texts())

    def test_the_tracker_is_written_once_and_only_after_a_story_is_picked(self):
        self.open()
        self.press("sx_start")
        self.press("sx_to_tracker", where=B.case_store_label(self.app))
        plan, story = [c for c in self.controls() if isinstance(c, ft.Dropdown)]
        plan.on_select(types.SimpleNamespace(control=types.SimpleNamespace(value="7")))
        story.on_select(types.SimpleNamespace(control=types.SimpleNamespace(value="12")))
        self.assertEqual(self.wrote, [])
        self.press("sx_write_n", n=1)
        self.assertEqual(self.wrote, [(7, 12, ["One"])])

    def test_a_viewer_gets_no_tracker_button(self):
        self.app.readonly = True
        self.open()
        self.app._site_explorer._work()
        self.assertNotIn(strings.t("sx_to_tracker", where=B.case_store_label(self.app)), self.texts() + str(
            [getattr(c, "content", "") for c in self.controls()]))

    def test_a_failure_is_said_in_words(self):
        self.open()
        with mock.patch.object(X, "explore", side_effect=X.CannotExplore("Signing in didn't work")):
            self.press("sx_start")
        self.assertIn("Signing in didn't work", self.texts())
        self.assertFalse(self.app._site_explorer.running)


if __name__ == "__main__":
    unittest.main()
