"""The Sprint Plan, Regression Plan and Task Workload: what their files and screens say,
on Jira and in the Arabic app."""
import os
import re
import tempfile
import types
import unittest
from unittest import mock

import flet as ft
import openpyxl

import backend_setup as B
import engine as E
import regression as R
import strings
import task_manager as TM
import theme as T
import users_screen

LANGS = ("en", "ar", "fr", "tr", "es", "de", "nl")
ROWS = [{"id": "DEMO-1", "title": "First", "state": "Done", "priority": 1, "cases": 2, "hours": 591.46, "assignee": "Mona",
         "feature_id": "DEMO-9", "feature_name": "Cart"},
        {"id": "DEMO-2", "title": "Second", "state": "Done", "priority": 2, "cases": 4, "hours": 2, "assignee": "Mona",
         "feature_id": "DEMO-9", "feature_name": "Cart"}]


def walk(c):
    yield c
    for attr in ("content", "controls"):
        v = getattr(c, attr, None)
        for child in v if isinstance(v, list) else [v]:
            if isinstance(child, ft.Control):
                yield from walk(child)


def texts(root):
    return [str(c.value) for c in walk(root) if isinstance(c, ft.Text)]


class Plans(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)
        strings.set_ui_lang("en")
        for patch in (mock.patch("platform_caps.export_base_dir", lambda: folder.name),
                      mock.patch.object(B, "item_url", lambda *a, **k: ""),
                      mock.patch.object(B, "list_members", lambda *a, **k: [], create=True),
                      mock.patch.object(B, "fetch_sprints", lambda *a, **k: [])):
            patch.start()
            self.addCleanup(patch.stop)

    def app(self, backend="jira_zephyr", mode="create"):
        app = types.SimpleNamespace(
            project="Demo", page=mock.MagicMock(), creds={"backend": backend}, connected=True, readonly=False, plan_id=1, plan_name="Plan",
            emails="", user={"role": "Admin"}, active="testplan", _plans=[{"id": 1, "name": "Plan"}], _reg_mode=mode, _members_cache=[], _members_cache_project="Demo",
            _members_loading=False, _dd_closers=[], _dd_syncers={}, can=lambda *a: True, render=lambda *a, **k: None,
            ui_safe=lambda f: f(), _bg=lambda f: None, _toast=mock.Mock(), _err=mock.Mock(), _load_plans=lambda: None,
            shell=lambda title, sub, body, **k: body)
        R._init(app)
        rows = [dict(r) for r in ROWS]
        app._reg_plans_for = app._cp_iter_for = "Demo"
        app._cp_iterations = [{"name": "Sprint 1", "path": "77"}]
        app._cp_rows = app._cp_all_rows = app._reg_selected_rows = rows
        app._cp_story_ids = [r["id"] for r in rows]
        app._cp_res_names = app._reg_res_names = ["Mona"]
        app._cp_calculated, app._cp_sprint_name, app._cp_sprint_paths = True, "Sprint 1", ["77"]
        app._reg_res_count, app._reg_effort_mode = 1, True
        app._reg_plans_selected = [{"id": 1, "name": "Plan"}]
        app._reg_selected = [{"id": r["id"], "title": r["title"], "plan_id": 1} for r in rows]
        return app

    def sheet(self, **kw):
        return openpyxl.load_workbook(R.export_xlsx(self.app(**kw))).active

    def column(self, ws, c=1):
        return [x.value for x in next(ws.iter_cols(min_col=c, max_col=c))]

    # ── files ──
    def test_sprint_plan_files_name_the_feature(self):
        self.assertIn("Cart", self.column(self.sheet()))
        self.assertNotIn("No Feature", self.column(self.sheet()))
        import docx
        doc = docx.Document(R.export_docx(self.app()))
        self.assertIn("Feature: Cart", [p.text for p in doc.paragraphs])
        self.assertIn("[DEMO-9] Cart", R._plan_html(R.plan_payload(self.app())))

    def test_sprint_plan_files_leave_out_what_it_does_not_have(self):
        import docx
        labels = self.column(self.sheet())
        self.assertNotIn("Plan ID", labels)
        self.assertNotIn("Avg min / case", labels)
        words = [r.cells[0].text for r in docx.Document(R.export_docx(self.app())).tables[0].rows]
        self.assertNotIn("Plan ID", words)
        self.assertNotIn("Effort model", words)
        labels = self.column(self.sheet(mode="existing"))
        self.assertTrue({"Plan ID", "Avg min / case"} <= set(labels))

    def test_the_labels_of_a_file_are_in_one_language(self):
        import docx
        strings.set_ui_lang("ar")
        for mode in ("create", "existing"):
            words = [c.value for row in self.sheet(mode=mode).iter_rows() for c in row if isinstance(c.value, str)]
            self.assertFalse([w for w in words if re.search("[\u0600-\u06ff]", w)])
            self.assertTrue({"Resources", "Stories"} <= set(words))
            doc = docx.Document(R.export_docx(self.app(mode=mode)))
            words = [p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells]
            self.assertFalse([w for w in words if re.search("[\u0600-\u06ff]", w)])

    def test_filter_arrows_do_not_cover_number_headings(self):
        head = next(r for r in self.sheet(mode="existing").iter_rows() if r[0].value == "Feature")
        for c in head:
            if c.alignment.horizontal == "right":
                self.assertGreaterEqual(c.alignment.indent, 3, c.value)
        self.assertEqual(sum(c.alignment.horizontal == "right" for c in head), 2)

    def test_users_file_has_the_organization_name(self):
        path = os.path.join(tempfile.mkdtemp(), "x.xlsx")
        users_screen.export_users_xlsx([{"email": "a@example.com", "org_id": "o1"}, {"email": "b@example.com", "org_id": "gone"}, {}],
                                       path, {"o1": "Demo Org"})
        self.assertEqual(self.column(openpyxl.load_workbook(path).active, 3), ["Organization", "Demo Org", "gone", None])

    def test_workload_says_the_sprint_by_name_and_the_task_count(self):
        app = self.app()
        TM._init(app)
        app._tm_iterations = [{"name": "Sprint 1", "path": "77"}, {"name": "Payments", "path": "78"}]
        res = {"iteration": "78", "assignee": "m@example.com", "tasks": [], "count": 12}
        for backend, want in (("jira_zephyr", "Payments"), ("azure", "78")):
            app.creds = {"backend": backend}
            app._tm_iteration, app._tm_report_user, app._tm_scope_mode = "78", "m@example.com", "sprint"
            with mock.patch.object(B, "fetch_task_stats", lambda *a, **k: dict(res)), mock.patch.object(TM.threading, "Thread") as thread, \
                    mock.patch.object(TM.threading, "Timer"):
                TM._calc_report(app)
                thread.call_args.kwargs["target"]()
            self.assertEqual(app._tm_report_result["iteration"], want)
        app._tm_report_result["iteration"] = "Payments"
        ws = openpyxl.load_workbook(TM._tm_export_xlsx(app, app._tm_report_result)).active
        info = dict(zip(self.column(ws), self.column(ws, 2)))
        self.assertEqual((info["Sprint"], info["Tasks"]), ("Payments", 12))

    # ── screens ──
    def test_save_windows_say_what_is_saved(self):
        for lang in LANGS:
            strings.set_ui_lang(lang)
            app = self.app()
            TM._init(app)
            for row, what in ((R._export_row(app), "nav_testplan"), (TM._tm_export_row(app, {"tasks": [], "iteration": "1"}), "nav_task_manager")):
                row = row if isinstance(row, ft.Control) else ft.Column(list(row))
                with mock.patch("image_assets.choose_save_path") as choose:
                    next(c for c in walk(row) if isinstance(c, ft.OutlinedButton)).on_click(None)
                self.assertIn(strings.t(what), choose.call_args.args[1])

    def test_no_azure_button_when_the_stories_are_not_in_azure(self):
        for backend, there in (("jira_zephyr", False), ("xray", False), ("azure", True)):
            strings.set_ui_lang("en")
            shown = " ".join(texts(R.test_plan_screen(self.app(backend))))
            self.assertIn("DEMO-1", shown)
            self.assertEqual("Assign to tester" in shown, there, backend)
            self.assertEqual("Assigned To Tester" in shown, there, backend)

    def test_the_arabic_screens_have_no_english_counts(self):
        for lang in LANGS:
            strings.set_ui_lang(lang)
            for build in (R.screen, R.test_plan_screen):
                said = texts(build(self.app(mode="existing")))
                left = [t for t in said if re.search(r"\b(stories|story|cases|workdays?|Page|rows)\b", t) and lang == "ar"]
                self.assertEqual(left, [])
                if lang != "en":
                    self.assertFalse([t for t in said if t.startswith("Example:")])
        strings.set_ui_lang("en")
        said = texts(R.screen(self.app(mode="existing")))
        self.assertIn("2 stories · 6 cases", said)
        self.assertTrue([t for t in said if t.startswith("Example: a P1 story with 33 cases")])

    def test_arabic_keeps_a_number_and_its_latin_unit_together(self):
        strings.set_ui_lang("ar")
        said = texts(R.screen(self.app(mode="existing")))
        self.assertIn("\u2066593.46 h\u2069", said)

    def test_cells_start_where_the_language_starts(self):
        for lang, x in (("en", -1), ("ar", 1)):
            strings.set_ui_lang(lang)
            hours = next(c for c in walk(R.screen(self.app(mode="existing")))
                         if isinstance(c, ft.Container) and c.width == 128 and "591.46" in texts(c))
            self.assertEqual(hours.alignment.x, x)
            # The bar leaves room for a long number, so it does not reach the avatar beside it.
            bar = next(c for c in hours.content.controls if isinstance(c, ft.Container))
            self.assertLessEqual(bar.width, 52)


if __name__ == "__main__":
    unittest.main()
