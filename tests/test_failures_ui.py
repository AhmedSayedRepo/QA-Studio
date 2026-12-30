"""The review dialog for failed tests: driven through its real controls, with a
fake tracker. Nothing is filed without a press, and never twice."""
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backend_setup as B  # noqa: E402
import failed_tests as F  # noqa: E402
import strings  # noqa: E402
from test_bug_report import Folder, a_test  # noqa: E402

try:
    import flet as ft
    import failures_ui as U
except Exception:  # pragma: no cover - flet is installed on dev PCs
    U = None


def walk(c):
    if c is None or isinstance(c, str):
        return
    yield c
    for name in ("title", "content", "controls", "actions"):
        v = getattr(c, name, None)
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            if x is not None and not isinstance(x, (str, int, float)):
                yield from walk(x)


@unittest.skipIf(U is None, "flet not importable")
class Review(Folder):
    def app(self, **kw):
        app = types.SimpleNamespace(
            _auto_out_dir=self.dir, _auto_target="playwright", _auto_running=False, readonly=False, creds={},
            project="P", shown=[], toasts=[], opened=[], copied=[], filed=[])
        app._auto_project_dir = lambda: self.dir
        app._bg = lambda fn: fn()
        app.ui_safe = lambda fn: fn()
        app._toast = app.toasts.append
        app._show_dialog = app.shown.append
        app._close_dialog = lambda: None
        app._open_url = app.opened.append
        app._copy_text_to_clipboard = lambda text, ok: app.copied.append(text)
        app.__dict__.update(kw)
        return app

    def setUp(self):
        super().setUp()
        self.similar = []
        self.answer = {"ok": True, "key": "SS-90", "url": "https://t.test/SS-90", "error": "", "notes": []}
        self.calls = []
        for name, fn in (("can_file_bugs", lambda app: True),
                         ("find_similar_bugs", lambda app, s: self.similar),
                         ("file_bug", lambda app, bug, shot=None: self.calls.append((bug, shot)) or self.answer)):
            p = mock.patch.object(B, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def dialog(self, app):
        U.open_review(app)
        self.assertEqual(app.toasts, [])
        return app.shown[-1]

    def texts(self, dlg):
        return " | ".join(str(c.value if isinstance(c, ft.Text) else c.content) for c in walk(dlg)
                          if isinstance(c, ft.Text) or isinstance(getattr(c, "content", None), str))

    def press(self, dlg, key, **kw):
        label = strings.t(key, **kw)
        for c in walk(dlg):
            if getattr(c, "on_click", None) and not getattr(c, "disabled", False) and (
                    getattr(c, "content", None) == label
                    or any(getattr(x, "value", None) == label for x in walk(c))):
                return c.on_click(None)
        self.fail("no button %r in: %s" % (label, self.texts(dlg)))

    def test_the_button_counts_the_failures_and_hides_without_any(self):
        self.write(a_test())
        app = self.app()
        self.assertIn("(1)", self.texts(U.button_content(app)))
        self.assertIsNone(U.button_content(self.app(_auto_running=True)))
        self.write(a_test(status="passed", error="", failed_step=None))
        self.assertIsNone(U.button_content(app))

    def test_no_project_folder_is_not_an_error(self):
        app = self.app(_auto_out_dir=None)
        app._auto_project_dir = lambda: ""
        self.assertIsNone(U.button_content(app))

    def test_the_list_shows_each_failure_and_saves_a_correction(self):
        self.write(a_test())
        dlg = self.dialog(self.app())
        self.assertIn("Pays", self.texts(dlg))
        pick = next(c for c in walk(dlg) if isinstance(c, ft.Dropdown))
        pick.value = "environment"
        pick.on_select(types.SimpleNamespace(control=pick))
        self.assertEqual(F.agreement()[1], 1)

    def test_a_draft_can_be_edited_and_copied(self):
        self.write(a_test())
        app = self.app()
        dlg = self.dialog(app)
        self.press(dlg, "ft_draft")
        next(c for c in walk(dlg) if isinstance(c, ft.TextField)).value = "My own words"
        self.press(dlg, "ft_copy")
        self.assertTrue(app.copied[0].startswith("Summary: My own words"))
        self.assertEqual(self.calls, [])

    def test_filing_sends_the_edited_draft_with_the_picture_once(self):
        self.write(a_test())
        app = self.app()
        dlg = self.dialog(app)
        self.press(dlg, "ft_draft")
        next(c for c in walk(dlg) if isinstance(c, ft.TextField)).value = "My own words"
        self.press(dlg, "ft_file", where="Azure DevOps")
        (bug, shot), = self.calls
        self.assertEqual((bug["summary"], shot), ("My own words", ("failure.png", b"\x89PNG")))
        self.assertNotIn(strings.t("ft_file", where="Azure DevOps"), self.texts(dlg))
        # Opened again: the bug is there, and there is no second draft to file.
        dlg = self.dialog(app)
        self.press(dlg, "ft_filed", bug="SS-90")
        self.assertEqual(app.opened, ["https://t.test/SS-90"])
        self.assertNotIn(strings.t("ft_draft"), self.texts(dlg))

    def test_a_similar_bug_stops_the_first_press(self):
        self.write(a_test())
        self.similar = [{"key": "SS-7", "title": "Pays wrong", "state": "Open", "url": "https://t.test/SS-7"}]
        dlg = self.dialog(self.app())
        self.press(dlg, "ft_draft")
        self.press(dlg, "ft_file", where="Azure DevOps")
        self.assertEqual(self.calls, [])
        self.press(dlg, "ft_file_anyway")
        self.assertEqual(len(self.calls), 1)

    def test_a_search_that_fails_is_not_read_as_no_similar_bug(self):
        self.write(a_test())
        dlg = self.dialog(self.app())
        self.press(dlg, "ft_draft")
        with mock.patch.object(B, "find_similar_bugs", side_effect=RuntimeError("offline")):
            self.press(dlg, "ft_file", where="Azure DevOps")
        self.assertEqual(self.calls, [])
        self.assertIn("offline", self.texts(dlg))

    def test_a_refused_bug_says_why_and_can_be_tried_again(self):
        self.write(a_test())
        self.answer = dict(self.answer, ok=False, error="no permission")
        dlg = self.dialog(self.app())
        self.press(dlg, "ft_draft")
        self.press(dlg, "ft_file", where="Azure DevOps")
        self.assertIn("no permission", self.texts(dlg))
        self.press(dlg, "ft_file", where="Azure DevOps")
        self.assertEqual(len(self.calls), 2)

    def test_two_quick_presses_file_one_bug(self):
        self.write(a_test())
        waiting = []
        app = self.app()
        dlg = self.dialog(app)
        self.press(dlg, "ft_draft")
        app._bg = waiting.append
        self.press(dlg, "ft_file", where="Azure DevOps")
        self.press(dlg, "ft_file", where="Azure DevOps")
        for fn in waiting:
            fn()
        self.assertEqual(len(self.calls), 1)

    def test_only_copy_without_a_tracker(self):
        self.write(a_test())
        with mock.patch.object(B, "can_file_bugs", lambda app: False):
            dlg = self.dialog(self.app())
            self.press(dlg, "ft_draft")
        self.assertIn(strings.t("ft_copy_only"), self.texts(dlg))
        self.assertNotIn(strings.t("ft_file", where="Azure DevOps"), self.texts(dlg))

    def test_only_pictures_are_opened_or_attached(self):
        open(os.path.join(self.dir, "run.bat"), "w").close()
        self.assertEqual(U.screenshot_path(self.dir, {"screenshot": "run.bat"}), "")
        self.assertTrue(U.screenshot_path(self.dir, {"screenshot": "shot.png"}))
        with mock.patch.object(U, "MAX_SHOT", 2):
            self.assertIsNone(U._screenshot_file(self.dir, {"screenshot": "shot.png"}))


del Folder      # its own tests live in test_bug_report

if __name__ == "__main__":
    unittest.main()
