"""The Excel exports share one look (excel_style), and the look never touches the data."""
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import openpyxl

import engine as E
import regression as R
import strings
import task_manager as TM

NAMES = ["Mona Adel", "Karim Nabil"]
ROWS = [{"id": 11, "title": "=Totals match, " + "long text " * 12, "state": "Done", "priority": 1, "cases": 4, "hours": 1.5, "feature_name": "Cart"},
        {"id": 12, "title": "المستخدم يسجل الدخول", "state": "Waiting", "priority": 2, "cases": 1200, "hours": 2, "feature_name": ""}]


class ExcelLook(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, strings, "UI_LANG", strings.UI_LANG)
        strings.UI_LANG = "en"
        for target in ("platform_caps.export_base_dir",):
            patch = mock.patch(target, lambda: folder.name)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(E, "AZURE_ORG", "demo")
        patch.start()
        self.addCleanup(patch.stop)

    def app(self, rows=ROWS, names=NAMES, mode="existing"):
        return types.SimpleNamespace(project="Shop", creds={}, plan_name="Sprint 1", _reg_mode=mode, _reg_selected_rows=rows,
                                     _reg_res_names=names, _reg_res_count=len(names), _reg_plans_selected=[], _cp_rows=rows,
                                     _cp_res_names=names, _cp_sprint_name="Sprint 1", _cp_sprint_paths=[])

    def plan(self, **kw):
        return openpyxl.load_workbook(R.export_xlsx(self.app(**kw))).active

    def workload(self, tasks):
        return openpyxl.load_workbook(TM._tm_export_xlsx(self.app(), {
            "iteration": "Sprint 1", "assignee": "m@example.com", "tasks": tasks,
            "total_original_estimate": 4, "total_completed_work": 1.25})).active

    def usage(self):
        row = {"date": "2026-12-01", "user": "m@example.com", "provider": "p", "model": "m", "calls": 1200,
               "input_tokens": 15230, "output_tokens": 9, "cost_usd": None}
        return openpyxl.load_workbook(E.export_usage_xlsx({"rows": [row], "unpriced_calls": 1, "totals": {
            "calls": 1200, "input_tokens": 15230, "output_tokens": 9, "cost_usd": 0.5}})).active

    def test_regression_plan(self):
        ws = self.plan()
        self.assertEqual([c.value for c in ws[9]], ["Feature", "Story ID", "Title", "State", "Priority", "Test cases", "Est. hours", "Assignee"])
        self.assertEqual((ws.title, ws.freeze_panes, ws.auto_filter.ref), ("Regression Test Plan", "A10", "A9:H13"))
        self.assertEqual((ws["C11"].value, ws["C11"].data_type), (ROWS[0]["title"], "s"))
        self.assertTrue(ws["C11"].alignment.wrap_text)
        self.assertEqual(ws["B11"].hyperlink.target, "https://dev.azure.com/demo/Shop/_workitems/edit/11")
        self.assertEqual((ws["F13"].number_format, ws["G11"].number_format, ws["G11"].value), ("#,##0", "#,##0.0#", 1.5))
        self.assertEqual((ws["H11"].alignment.horizontal, ws["E14"].value, ws["F14"].value), ("left", "TOTAL", 1204))
        # An Arabic title reads from the right in an English sheet too.
        self.assertEqual((ws["C13"].alignment.horizontal, ws["C13"].alignment.readingOrder), ("right", 2))
        self.assertNotEqual(ws["D11"].fill.fgColor.rgb, ws["D13"].fill.fgColor.rgb)

    def test_sprint_plan_has_no_cases_column(self):
        ws = self.plan(mode="create")
        self.assertEqual([c.value for c in ws[9]], ["Feature", "Story ID", "Title", "State", "Priority", "Est. hours", "Assignee"])
        self.assertEqual((ws["F9"].alignment.horizontal, ws["G9"].alignment.horizontal, ws["F11"].number_format), ("right", "left", "#,##0.0#"))

    def test_a_big_team_is_not_cut(self):
        names = ["Person Number %d" % n for n in range(40)]
        ws = self.plan(names=names)
        self.assertEqual(ws["B7"].value, ", ".join(names))
        self.assertTrue(ws["B7"].alignment.wrap_text and ws.row_dimensions[7].height > 30)
        self.assertEqual([str(m) for m in ws.merged_cells.ranges], ["B7:H7"])

    def test_workload(self):
        ws = self.workload([{"id": 5, "title": "Task", "parent_title": "", "state": "", "original_estimate": 4, "completed_work": 1.25}])
        self.assertEqual((ws.title, ws.freeze_panes, ws.auto_filter.ref), ("Task Report", "A7", "A6:F7"))
        self.assertEqual(ws["A7"].hyperlink.target, "https://dev.azure.com/demo/Shop/_workitems/edit/5")
        self.assertEqual((ws["D8"].value, ws["F8"].value), ("TOTAL", 1.25))

    def test_no_tasks_no_filter(self):
        self.assertIsNone(self.workload([]).auto_filter.ref)

    def test_usage(self):
        ws = self.usage()
        self.assertEqual((ws.freeze_panes, ws.auto_filter.ref, ws["I2"].value), ("A2", "A1:I2", "—"))
        self.assertEqual((ws["G2"].number_format, ws["I3"].number_format), ("#,##0", "#,##0.0000"))

    def test_users_and_sender_audit(self):
        import orgs_screen
        import users_screen
        path = os.path.join(tempfile.mkdtemp(), "x.xlsx")
        users_screen.export_users_xlsx([
            {"email": "a@example.com", "name": "\u0645\u0646\u0649\x07", "org_id": "org", "role": "Admin", "status": "active", "confirmed": True,
             "last_sign_in_at": "2027-01-01T21:30:05.123+02:00", "access_expires_at": None, "created_at": "soon"}], path)
        ws = openpyxl.load_workbook(path).active
        self.assertEqual([c.value for c in ws[2]], ["a@example.com", "\u0645\u0646\u0649", "org", "Admin", "active", True,
                                                    datetime(2027, 1, 1, 19, 30, 5), None, "soon"])
        self.assertEqual((ws["G2"].number_format, ws.auto_filter.ref, ws.freeze_panes), ("yyyy-mm-dd hh:mm", "A1:I2", "A2"))
        orgs_screen.export_audit_xlsx([
            {"org_id": "1", "created_at": "2027-01-01T10:00:00Z", "actor_email": "a@example.com", "actor_id": "u", "event": "email_test_failed",
             "details": {"error": "\u062e\u0637\u0623"}}, {"org_id": "gone"}], {"1": "Demo"}, path)
        ws = openpyxl.load_workbook(path).active
        self.assertEqual([c.value for c in ws[2]], [datetime(2027, 1, 1, 10), "1", "Demo", "a@example.com", "u", "email_test_failed",
                                                    '{"error": "\u062e\u0637\u0623"}'])
        self.assertEqual((ws["C3"].value, ws["G3"].value), ("gone", None))

    def test_arabic_app_gives_right_to_left_sheets(self):
        self.assertFalse(self.usage().sheet_view.rightToLeft)
        strings.UI_LANG = "ar"
        for ws in (self.plan(), self.workload([]), self.usage()):
            self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(self.plan()["H9"].alignment.horizontal, "right")


if __name__ == "__main__":
    unittest.main()
