"""Sender events are on the Audit screen: they export from there, and an organization's
email status leads to them."""
import os
import tempfile
import types
import unittest
from unittest import mock

import flet as ft
import openpyxl

import audit_screen
import main
import orgs_screen
import strings
from tests.test_plan_screens_and_files import walk

ROWS = [{"_kind": "sender", "action": "email_test_failed", "event": "email_test_failed", "org_id": "o1", "actor_email": "a@example.com",
         "created_at": "2027-01-01T10:00:00Z"},
        {"_kind": "admin", "action": "user.updated", "org_id": "o1", "created_at": "2027-01-01T11:00:00Z"},
        {"_kind": "sender", "action": "email_settings_saved", "event": "email_settings_saved", "org_id": "o2", "created_at": "2027-01-01T12:00:00Z"}]


class SenderEvents(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)
        strings.set_ui_lang("en")
        self.app = types.SimpleNamespace(
            user={"role": "SuperAdmin"}, active="audit", _audit_rows=[dict(r) for r in ROWS], _audit_org_id="", _toast=mock.Mock(), _err=mock.Mock(),
            _audit_filters={"period": ""}, _orgs_list=[{"id": "o1", "name": "Demo Org"}, {"id": "o2", "name": "Other"}],
            ui_safe=lambda f: f(), render=mock.Mock(), goto=mock.Mock(), can_open_screen=lambda s: True, shell=lambda title, sub, body, **k: body)
        for patch in (mock.patch("auth_supabase.can_manage_users", lambda u: True), mock.patch("auth_supabase.is_super_admin", lambda u: True),
                      mock.patch("orgs_screen._load", lambda *a, **k: None), mock.patch("platform_caps.open_folder"),
                      mock.patch("platform_caps.export_base_dir", lambda: self.folder),
                      mock.patch("orgs_screen.threading.Thread", lambda target, daemon=None: types.SimpleNamespace(start=target))):
            patch.start()
            self.addCleanup(patch.stop)

    def export(self):
        tip = strings.t("tenant_tip_audit_export")
        next(c for c in walk(audit_screen.screen(self.app)) if getattr(c, "tooltip", None) == tip and c.on_click).on_click(None)
        found = [os.path.join(d, f) for d, _, names in os.walk(self.folder) for f in names]
        return [[c.value for c in row] for row in openpyxl.load_workbook(found[0]).active.iter_rows(min_row=2)] if found else None

    def test_the_file_has_the_sender_events_shown(self):
        self.app._audit_filters["event"] = "email_test_failed"
        rows = self.export()
        self.assertEqual([(r[2], r[5]) for r in rows], [("Demo Org", "email_test_failed")])

    def test_admin_events_are_not_in_it(self):
        self.assertEqual([r[5] for r in self.export()], ["email_test_failed", "email_settings_saved"])

    def test_nothing_to_export_says_so(self):
        self.app._audit_filters["event"] = "user.updated"
        self.assertIsNone(self.export())
        self.app._toast.assert_called_once_with(strings.t("org_audit_export_empty"))

    def test_sender_filter_keeps_only_sender_events(self):
        kept = audit_screen._filter_rows(ROWS, {"event": "sender", "period": ""})
        self.assertEqual([r["_kind"] for r in kept], ["sender", "sender"])
        options = [o.key for c in walk(audit_screen.screen(self.app)) if isinstance(c, ft.Dropdown) for o in c.options]
        self.assertIn("sender", options)

    def test_an_organizations_sender_events_open_on_the_audit_screen(self):
        audit_screen.show_sender_events(self.app, "o1")
        self.assertTrue(callable(main.QAStudio.goto))
        self.assertEqual((self.app._audit_org_id, self.app._audit_rows, self.app._audit_filters["event"], self.app._audit_filters["period"]),
                         ("o1", None, "sender", ""))
        self.app.goto.assert_called_once_with("audit")

    def test_a_late_answer_for_another_organization_is_dropped(self):
        self.app._audit_rows = None
        def slow(org):
            self.app._audit_org_id = "o2"       # opened while this was on its way
            return True, {"rows": [{"org_id": "o1"}]}
        with mock.patch("auth_supabase.get_admin_audit", slow), mock.patch("auth_supabase.get_org_email_audit_feed", lambda **k: (True, {})):
            audit_screen._load(self.app, "o1", force=True)
        self.assertIsNone(self.app._audit_rows)


if __name__ == "__main__":
    unittest.main()
