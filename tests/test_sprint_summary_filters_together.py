"""Sprint Summary with the real Flet: a status filter, then a bug filter."""
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import flet as ft  # noqa: E402
from flet.controls.object_patch import ObjectPatch  # noqa: E402

import backend_setup  # noqa: E402
import modals  # noqa: E402

DATA = {"plan_name": "P", "iteration": "Sprint 1", "url_map": {},
        "stories": [{"id": "ST-%d" % i, "title": "t", "state": s, "test_cases": 1, "assigned_to": "A"}
                    for i, s in enumerate(("Done", "New", "New"))],
        "bugs": [{"id": "B-%d" % i, "title": "Bug %d" % i, "state": s, "tags": "", "url": ""}
                 for i, s in enumerate(("Fixed", "Reopened"))]}


def _walk(c):
    yield c
    for name in ("content", "controls"):
        value = getattr(c, name, None)
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ft.Control):
                yield from _walk(child)


class FiltersTogether(unittest.TestCase):
    def open(self):
        app = mock.MagicMock(creds={"backend": "jira_zephyr"}, project="DEMO", plan_id="1", emails="", readonly=False)
        app.ui_safe = app._bg = lambda f: f()
        # The status line of the loading screen would never end without a thread.
        calls = []
        app._bg = lambda f: calls.append(f) if f.__name__ == "_cycle_status" else f()
        with mock.patch.object(backend_setup, "sprint_summary_available", return_value=True), \
                mock.patch.object(backend_setup, "sprint_summary", return_value=DATA):
            modals.open_sprint_summary(app)
        self.body = app._show_dialog.call_args.args[0].content.content.controls[0].content

    def click(self, start):
        """Click, and then do what Flet does with the change on the page."""
        before = list(self.body.controls)
        hit = [c for c in _walk(self.body) if getattr(c, "on_click", None) and str(c.tooltip or "").startswith(start)]
        self.assertEqual(len(hit), 1, start)
        hit[0].on_click(types.SimpleNamespace(control=hit[0]))
        ObjectPatch.from_diff(before, self.body.controls, control_cls=ft.BaseControl)

    def texts(self):
        return [c.value for c in _walk(self.body) if isinstance(c, ft.Text)]

    def test_the_bug_list_opens_after_a_status_filter(self):
        self.open()
        for status in ("New", "Done"):
            self.click(status + ":")
            self.assertEqual(sum(hasattr(c, "_frozen") for c in _walk(self.body)), 0, "Flet froze part of the window")
        self.click("Fixed")
        self.assertIn("B-0", self.texts())
        self.click("New:")
        self.click("Reopened")
        self.assertIn("B-1", self.texts())


if __name__ == "__main__":
    unittest.main()
