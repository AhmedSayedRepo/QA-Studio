"""Settings > Connect to Claude: the steps by hand are always shown, and the file
is only opened when Windows has an app for it."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import platform_caps  # noqa: E402
import strings  # noqa: E402
from test_failures_ui import walk  # noqa: E402

try:
    import flet as ft
    import claude_link_ui as U
except Exception:  # pragma: no cover - flet is installed on dev PCs
    U = None


@unittest.skipIf(U is None, "flet not importable")
class Connect(unittest.TestCase):
    def connect(self, known):
        with tempfile.TemporaryDirectory() as d:
            opened, shown = [], []
            app = types.SimpleNamespace(_show_dialog=shown.append, _close_dialog=lambda: None, _err=self.fail)
            with mock.patch.object(U.store, "CRED_DIR", d), mock.patch.object(platform_caps, "opens_with_an_app", lambda ext: known), \
                    mock.patch.object(U.step_review_ui, "open_file", lambda p: opened.append(p) or True):
                U.connect(app)
            self.assertTrue(shown)
            text = " ".join(str(c.value) for c in walk(shown[0]) if isinstance(c, ft.Text))
            self.assertIn(os.path.join(d, "qa-studio.mcpb"), text)
            self.assertIn("Install Extension", text)
            return opened, text

    def test_no_app_for_the_file_means_no_pick_an_app_window(self):
        opened, text = self.connect(False)
        self.assertEqual(opened, [])
        self.assertIn(strings.t("set_claude_by_hand"), text)

    def test_claude_opens_and_the_steps_are_there_if_it_did_not(self):
        opened, text = self.connect(True)
        self.assertEqual(len(opened), 1)
        self.assertIn(strings.t("set_claude_opened"), text)

    def test_a_file_that_cannot_be_written_is_said(self):
        said = []
        with mock.patch.object(U.claude_link, "build", side_effect=OSError("disk full")):
            U.connect(types.SimpleNamespace(_err=said.append, _show_dialog=lambda d: self.fail("shown")))
        self.assertIn("disk full", said[0])


if __name__ == "__main__":
    unittest.main()
