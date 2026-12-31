"""Signing in again (after closing the app or an idle sign-out) opens Automation
on its first step with nothing ticked, and keeps everything that was filled in."""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

try:
    import flet as ft
    import main
    import store
    import auto_wizard as W
    from test_auto_wizard import Base
except Exception:  # pragma: no cover - flet is installed on dev PCs
    ft = main = None
    Base = unittest.TestCase

FILLED = {"auto_source_mode": "file", "auto_test_case_file": "/cases.csv",
          "auto_site_url": "https://x.example", "auto_login_user": "demo",
          "auto_login_pass": "pw", "auto_local_path": "/out", "auto_target": "cypress",
          "auto_live_inspection": False, "auto_run_push": True, "auto_existing_mode": "keep"}


@unittest.skipIf(main is None, "flet not importable")
class Reopen(Base):
    def ticks(self, st):
        def count(c):
            own = isinstance(c, ft.Icon) and c.icon == ft.Icons.CHECK
            kids = getattr(c, "controls", None) or [getattr(c, "content", None)]
            return own + sum(count(k) for k in kids if isinstance(k, ft.Control))
        return count(st["ui"]["stepper"])

    def test_back_on_the_first_step_without_ticks_and_the_answers_kept(self):
        app = self.app
        app.auto_source_mode, app.auto_test_case_file = "file", "/cases.csv"
        app.auto_site_url, app._auto_live_confirm = "https://x.example", True
        st = self.build()
        for n in (2, 3, 4):
            W.go(app, n)
        self.assertEqual((self.build()["step"], self.ticks(st)), (4, 3))
        app._auto_invalid = {"auto_local_path"}
        W.restart(app)
        self.assertEqual((self.build()["step"], self.ticks(st)), (1, 0))
        self.assertFalse(st["armed"], "it waits for a press")
        self.assertEqual((app.auto_test_case_file, app.auto_site_url, app.auto_local_path),
                         ("/cases.csv", "https://x.example", self.folder))
        self.click(st["ui"]["footer"], main.strings.t("wz_next", name=W.name_of(app, 2))).on_click(None)
        self.assertEqual((st["step"], self.ticks(st)), (2, 1))

    def test_a_countdown_left_running_does_not_move_the_new_session(self):
        app = self.app
        app._auto_selected, app._auto_buttons_ready = [], False
        st = self.build()
        app._auto_selected, app._auto_buttons_ready = [{"id": "S1", "title": "x"}], True
        W.poke(app)
        self.assertTrue(st["armed"])
        W.restart(app)
        with mock.patch.object(W.time, "sleep"):
            app.started[-1]()
        self.assertEqual(st["step"], 1)

    def test_signing_in_loads_the_accounts_own_source_and_options(self):
        app = main.QAStudio.__new__(main.QAStudio)
        app.page, app.user = mock.MagicMock(), {"id": "u1"}
        app._persist_theme = app._refresh_org_settings = app._refresh_identity_visuals = lambda *a: None
        app.auto_source_mode, app.auto_test_case_file = "backend", ""      # from the shared file
        W.state(app).update(step=4, reached=4)
        app._auto_live_confirm = True
        folder = tempfile.mkdtemp()
        self.addCleanup(store.set_user, None)
        with mock.patch.object(store, "CRED_DIR", folder), \
                mock.patch.object(store, "load", lambda: dict(FILLED, keys={}, theme=main.T.MODE)):
            app._switch_user_creds()
        self.assertEqual((app.auto_source_mode, app.auto_test_case_file, app._auto_target),
                         ("file", "/cases.csv", "cypress"))
        self.assertEqual((app.auto_live_inspection, app.auto_run_push, app.auto_existing_mode),
                         (False, True, "keep"))
        self.assertEqual((app.auto_site_url, app.auto_local_path), ("https://x.example", "/out"))
        self.assertEqual((W.state(app)["step"], W.state(app)["reached"], app._auto_live_confirm),
                         (1, 1, False))


if __name__ == "__main__":
    unittest.main()
