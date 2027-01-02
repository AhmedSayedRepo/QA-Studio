"""Task Manager on Jira: every task with Jira's own details, in the table, the files
and the email, and tasks updated from the report. Azure keeps its own shape."""
import copy
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import flet as ft
import openpyxl

import backend_setup as B
import strings
import task_manager as TM
import task_update_ui as U
from tracker.composite import CompositeBackend
from tracker.azure import AzureBackend
from tracker.errors import TrackerError
from tracker.jira_zephyr import JiraZephyrBackend

LANGS = ("en", "ar", "fr", "tr", "es", "de", "nl")
TYPES = {"values": [{"id": "5", "name": "Sub-task", "subtask": True}, {"id": "1", "name": "Story"}]}
PRIORITIES = [{"id": "2", "name": "High"}, {"id": "3", "name": "Medium"}]


def issue(key, title, kind="Sub-task", status=("In Progress", "indeterminate"), est=4, spent=1.5, left=2.5, parent=None,
          who="acc-1", due="2027-01-10", level=0):
    hours = lambda h: None if h is None else int(h * 3600)        # noqa: E731
    return {"id": key.split("-")[1], "key": key, "fields": {
        "summary": title, "issuetype": {"name": kind}, "priority": {"id": "2", "name": "High"}, "duedate": due,
        "status": {"name": status[0], "statusCategory": {"key": status[1]}}, "labels": ["api"],
        "assignee": {"accountId": who, "displayName": "Mona Adel"} if who else None,
        "parent": parent and {"key": parent[0], "fields": {"summary": parent[1], "issuetype": {"hierarchyLevel": level}}},
        "timeoriginalestimate": hours(est), "timespent": hours(spent), "timeestimate": hours(left),
        "timetracking": {k: v for k, v in (("originalEstimateSeconds", hours(est)), ("remainingEstimateSeconds", hours(left)))
                         if v is not None}}}


class FakeJira:
    """A Jira that remembers what is written to it. Nothing leaves this process."""

    def __init__(self, *issues):
        self.issues = {i["key"]: copy.deepcopy(i) for i in issues}
        self.jql, self.writes, self.refuse = [], [], ()

    def get(self, path, params=None, **kw):
        if path == "api/3/search/jql":
            self.jql.append(params["jql"])
            return {"issues": list(self.issues.values()), "isLast": True}
        if path.startswith("api/3/user/assignable"):
            return [{"accountId": "acc-1", "displayName": "Mona Adel"},        # no email: Jira hides it
                    {"accountId": "acc-2", "displayName": "Karim Nabil", "emailAddress": "k@example.com"}]
        if path.endswith("/issuetypes"):
            return TYPES
        if "/createmeta/" in path:
            return {"fields": [
                {"fieldId": "timetracking", "name": "Time tracking", "schema": {"type": "timetracking"}},
                {"fieldId": "priority", "name": "Priority", "required": True, "hasDefaultValue": True,
                 "schema": {"type": "priority"}, "allowedValues": PRIORITIES},
                {"fieldId": "assignee", "name": "Assignee", "schema": {"type": "user"}},
                {"fieldId": "customfield_1", "name": "Squad", "required": True, "schema": {"type": "string"}}]}
        key = path.split("/")[3]
        if path.endswith("/transitions"):
            return {"transitions": [{"id": "31", "name": "Finish", "to": {"name": "Done"}}]}
        if path.endswith("/editmeta"):
            return {"fields": {
                "summary": {"name": "Summary", "required": True, "schema": {"type": "string", "system": "summary"}},
                "assignee": {"name": "Assignee", "schema": {"type": "user"}},
                "priority": {"name": "Priority", "schema": {"type": "priority"}, "allowedValues": PRIORITIES},
                "duedate": {"name": "Due date", "schema": {"type": "date"}},
                "timetracking": {"name": "Time tracking", "schema": {"type": "timetracking"}},
                "labels": {"name": "Labels", "schema": {"type": "array", "items": "string"}},
                "components": {"name": "Components", "schema": {"type": "array", "items": "component"}},
                "description": {"name": "Description", "schema": {"type": "string", "system": "description"}}}}
        return copy.deepcopy(self.issues[key])

    def put(self, path, json=None, **kw):
        self._write("put", path, json)
        fields = self.issues[path.split("/")[3]]["fields"]
        for k, v in json["fields"].items():
            if k == "timetracking":
                for name, field in (("originalEstimate", "timeoriginalestimate"), ("remainingEstimate", "timeestimate")):
                    if name in v:
                        fields[field] = int(v[name][:-1]) * 60
            else:
                fields[k] = v

    def post(self, path, json=None, params=None, **kw):
        self._write("post", path, json, params)
        if path == "api/3/issue":
            return {"id": "99", "key": "SHOP-99"}
        fields = self.issues[path.split("/")[3]]["fields"]
        if path.endswith("/worklog"):
            fields["timespent"] = (fields["timespent"] or 0) + json["timeSpentSeconds"]
        else:
            fields["status"] = {"name": "Done", "statusCategory": {"key": "done"}}

    def _write(self, *what):
        if any(r in what[1] for r in self.refuse):
            raise TrackerError("Jira said no.")
        self.writes.append(what)


STORY = ("SHOP-10", "Pay by card")
ISSUES = (issue("SHOP-11", "Check the card form", parent=STORY),
          issue("SHOP-12", "اختبار الدفع", status=("منتهي", "done"), est=3, spent=3, left=0, parent=STORY),
          issue("SHOP-10", "Pay by card", kind="Story", status=("To Do", "new"), est=None, spent=None, left=None, due=None,
                parent=("SHOP-1", "Payments"), level=1))


def jira(*issues):
    fake = FakeJira(*(issues or ISSUES))
    return fake, JiraZephyrBackend(site="https://acme.atlassian.net", jira=fake, zephyr=object())


def walk(c):
    yield c
    for at in ("content", "controls", "actions", "title"):
        v = getattr(c, at, None)
        for i in v if isinstance(v, list) else [v]:
            if isinstance(i, ft.BaseControl):
                yield from walk(i)


def texts(c):
    return [x.value for x in walk(c) if isinstance(x, ft.Text) and x.value]


class App(types.SimpleNamespace):
    def __init__(self, backend="jira_zephyr"):
        super().__init__(project="SHOP", creds={"backend": backend, "jira_site": "https://acme.atlassian.net"}, connected=True,
                         readonly=False, page=mock.MagicMock(height=900), said=[], dialog=None, _members_cache=[], _members_cache_project="SHOP")
        TM._init(self)
        self._tm_ct_project = f"{backend}:SHOP"
        self._tm_members_full = [{"id": "acc-1", "name": "Mona Adel"}, {"id": "acc-2", "name": "Karim Nabil"}]
        self._tm_iter_for = self._tm_worktypes_for = "SHOP"
        self._tm_report_user, self._tm_iteration = "acc-1", "77"
        self._tm_iterations = [{"name": "Sprint 1", "path": "77"}]
        self._tm_ct_stories_for = ("SHOP", "77")

    ui_safe = staticmethod(lambda fn: fn())
    _bg = staticmethod(lambda fn: fn())
    render = _close_dropdowns = _open_url = _confirm = lambda self, *a, **k: None

    def _toast(self, text):
        self.said.append(text)

    _err = _toast
    shell = staticmethod(lambda title, sub, body: ft.Column([ft.Text(title), body]))

    def _show_dialog(self, d):
        self.dialog = d

    def _close_dialog(self):
        self.dialog = None


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, strings, "UI_LANG", strings.UI_LANG)
        strings.set_ui_lang("en")
        self.fake, self.be = jira()
        for p in (mock.patch("platform_caps.export_base_dir", lambda: folder.name),
                  mock.patch.object(B, "get_backend", lambda app: self.be)):
            p.start()
            self.addCleanup(p.stop)
        self.app = App()

    def calculate(self, app=None):
        app = app or self.app
        with mock.patch.object(TM.threading, "Thread") as thread, mock.patch.object(TM.threading, "Timer"):
            TM._calc_report(app)
            thread.call_args.kwargs["target"]()
        return app._tm_report_result


class Report(Case):
    def test_every_task_with_jiras_details(self):
        res = self.calculate()
        self.assertEqual(self.fake.jql, ['project = "SHOP" AND sprint = 77 AND assignee = "acc-1" ORDER BY key ASC'])
        self.assertEqual((res["tracker"], res["iteration"], res["assignee_name"], res["count"]), ("jira", "Sprint 1", "Mona Adel", 3))
        self.assertEqual((res["total_original_estimate"], res["total_completed_work"], res["total_remaining_work"]), (7, 4.5, 2.5))
        first = res["tasks"][0]
        self.assertEqual({k: first[k] for k in ("id", "type", "state", "state_kind", "priority", "due", "parent_id", "parent_title")},
                         {"id": "SHOP-11", "type": "Sub-task", "state": "In Progress", "state_kind": "wip", "priority": "High",
                          "due": "2027-01-10", "parent_id": "SHOP-10", "parent_title": "Pay by card"})
        self.assertEqual(res["tasks"][2]["parent_id"], "")         # its epic is not a story
        self.assertIsNone(self.app._tm_report_msg)
        self.assertEqual(self.fake.writes, [])

    def test_a_range_of_days_covers_the_last_day(self):
        self.app._tm_scope_mode, self.app._tm_start_date, self.app._tm_end_date = "dates", "2026-12-01", "2026-12-31"
        res = self.calculate()
        self.assertIn('updated >= "2026-12-01" AND updated < "2027-01-01"', self.fake.jql[0])
        self.assertNotIn("sprint", self.fake.jql[0])
        self.assertEqual(res["date_range"], "2026-12-01 – 2026-12-31")

    def test_says_when_jira_has_no_hours(self):
        self.fake, self.be = jira(ISSUES[2])
        self.calculate()
        self.assertEqual(self.app._tm_report_msg, ("warn", strings.t("tm_no_hours")))

    def test_screen_in_every_language(self):
        self.calculate()
        for lang in LANGS:
            strings.set_ui_lang(lang)
            said = texts(TM.screen(self.app))
            for want in ("SHOP-11", "Sub-task · SHOP-10 Pay by card", "High", "2027-01-10", strings.t("tm_col_logged"),
                         strings.t("tm_kpi_done"), strings.t("tm_create_subtasks")):
                self.assertIn(want, said, lang)
            self.assertFalse([t for t in said if "Azure" in t], lang)

    def test_people_without_an_email_can_be_picked(self):
        people = [o.text for c in walk(TM.screen(self.app)) if isinstance(c, ft.Dropdown) for o in c.options]
        self.assertIn("Mona Adel", people)

    def test_excel_pdf_and_email(self):
        res = self.calculate()
        ws = openpyxl.load_workbook(TM._tm_export_xlsx(self.app, res)).active
        self.assertEqual([c.value for c in ws[7]], ["Key", "Type", "Summary", "Parent", "Priority", "Due date", "Status",
                                                    "Original estimate (h)", "Time logged (h)", "Remaining (h)"])
        self.assertEqual([c.value for c in ws[8]], ["SHOP-11", "Sub-task", "Check the card form", "SHOP-10 Pay by card", "High",
                                                    "2027-01-10", "In Progress", 4, 1.5, 2.5])
        self.assertEqual([c.value for c in ws[11]][6:], ["TOTAL", 7, 4.5, 2.5])
        self.assertEqual(ws["A8"].hyperlink.target, "https://acme.atlassian.net/browse/SHOP-11")
        self.assertEqual(ws["G9"].fill.fgColor.rgb[-6:], TM._state_colors({"state": "Done"})[1].lstrip("#"))     # منتهي
        self.assertGreater(os.path.getsize(TM._tm_export_pdf(self.app, res)), 1000)
        html = TM._tm_report_html(self.app, res)
        for want in ("https://acme.atlassian.net/browse/SHOP-11", "SHOP-10 Pay by card", "due 2027-01-10", "Time logged", "Left"):
            self.assertIn(want, html)
        self.assertNotIn("dev.azure.com", html)


class Update(Case):
    def open(self, key="SHOP-11"):
        res = self.calculate()
        TM.screen(self.app)
        self.row = next(t for t in res["tasks"] if t["id"] == key)
        self.got = []
        window = U._Update(self.app, self.row, self.app._tm_members_full, lambda t, whole: self.got.append((t, whole)))
        window.show()
        return window

    def test_only_what_changed_is_sent(self):
        w = self.open()
        self.assertEqual(w.was["assignee"], "acc-1")
        self.assertNotIn("description", w.specs)        # rich text would lose its formatting
        self.assertNotIn("components", w.specs)
        w.now.update(original_estimate="6", duedate="", priority="3", log="1,5", status="31")
        w._save()
        self.assertEqual(self.fake.writes, [
            ("put", "api/3/issue/SHOP-11", {"fields": {"timetracking": {"originalEstimate": "360m", "remainingEstimate": "150m"},
                                                      "duedate": None, "priority": {"id": "3"}}}),
            ("post", "api/3/issue/SHOP-11/worklog", {"timeSpentSeconds": 5400}, None),
            ("post", "api/3/issue/SHOP-11/transitions", {"transition": {"id": "31"}}, None)])
        task, whole = self.got[0]
        self.assertTrue(whole)
        self.assertEqual((task["state"], task["original_estimate"], task["completed_work"]), ("Done", 6, 3))
        self.assertIsNone(self.app.dialog)

    def test_a_typed_remaining_is_kept_when_work_is_logged(self):
        w = self.open()
        w.now.update(remaining_estimate="5", log="1")
        w._save()
        self.assertEqual(self.fake.writes[1][3], {"adjustEstimate": "leave"})

    def test_work_is_not_logged_twice_after_a_refusal(self):
        w = self.open()
        self.fake.refuse = ("/transitions",)
        w.now.update(log="2", status="31")
        w._save()
        self.assertIn("Jira said no.", w.error.value)
        self.assertIn(strings.t("tm_upd_kept"), w.error.value)
        self.assertIsNotNone(self.app.dialog)
        self.fake.refuse = ()
        w._save()
        self.assertEqual([x[1].rsplit("/")[-1] for x in self.fake.writes], ["worklog", "transitions"])

    def test_wrong_values_are_not_sent(self):
        w = self.open()
        for fid, value in (("original_estimate", "two"), ("log", "-1"), ("duedate", "2027-02-30"), ("summary", " "), ("remaining_estimate", "nan")):
            w.now = dict(w.was, **{fid: value})
            w._save()
            self.assertTrue(w.error.value, fid)
        w.now = dict(w.was)
        w._save()
        self.assertEqual(w.error.value, strings.t("tm_upd_none"))
        self.assertEqual(self.fake.writes, [])

    def test_a_viewer_cannot_save(self):
        w = self.open()
        self.app.readonly = True
        w.now["log"] = "1"
        w._save()
        self.assertEqual(self.fake.writes, [])

    def test_the_report_follows(self):
        self.calculate()
        for who, count, word in (("acc-1", 3, "tm_upd_saved"), ("acc-2", 2, "tm_upd_moved")):
            button = next(c for c in walk(TM.screen(self.app)) if isinstance(c, ft.IconButton) and c.tooltip == "Update SHOP-11 in Jira")
            with mock.patch.object(U, "open_update") as opened:
                button.on_click(None)
            done = opened.call_args.args[3]
            done(dict(self.app._tm_report_result["tasks"][0], assignee_id=who, completed_work=9), True)
            self.assertEqual(self.app._tm_report_result["count"], count)
            self.assertEqual(self.app.said[-1], strings.t(word, id="SHOP-11"))


class Create(Case):
    def test_choices_reach_jira(self):
        app = self.app
        with mock.patch.object(TM.threading, "Thread") as thread:
            app._tm_worktypes_for = None
            TM._load_worktypes(app)
            thread.call_args.kwargs["target"]()
        app._tm_ct_stories = [{"id": "SHOP-10", "title": "Pay by card"}]
        app._tm_ct_selected = ["SHOP-10"]
        TM.screen(app)
        row = app._tm_ct_rows["SHOP-10"][0]
        self.assertEqual(row["shown"], ["customfield_1"])           # required, no default: there from the start
        row["shown"] += ["priority", "assignee", "original_estimate"]
        drops = [c for c in walk(TM.screen(app)) if isinstance(c, ft.Dropdown)]
        for label, value in (("Medium", "3"), ("Karim Nabil", "acc-2")):
            d = [c for c in drops if label in [o.text for o in c.options]][-1]
            d.value = value
            d.on_select(types.SimpleNamespace(control=d))
        row["summary"] = "Write cases"
        row["fields"].update(original_estimate="2.5", customfield_1="Web")
        with mock.patch.object(TM.threading, "Thread") as thread:
            TM._create_tasks(app)
            thread.call_args.kwargs["target"]()
        self.assertEqual(self.fake.writes[0][2]["fields"], {
            "project": {"key": "SHOP"}, "summary": "Write cases", "issuetype": {"id": "5"}, "parent": {"key": "SHOP-10"},
            "priority": {"id": "3"}, "assignee": {"accountId": "acc-2"}, "timetracking": {"originalEstimate": "150m"},
            "customfield_1": "Web"})


class Azure(Case):
    ROW = {"id": 5, "title": "Task", "state": "Active", "parent_id": 1, "parent_title": "Story", "original_estimate": 4.0, "completed_work": 1.0}

    def test_azure_looks_as_before(self):
        app = App("azure")
        self.be = types.SimpleNamespace(supports=lambda c: False)
        app._tm_report_result = {"iteration": "S", "assignee": "m@example.com", "tasks": [dict(self.ROW)], "count": 1,
                                 "total_original_estimate": 4.0, "total_completed_work": 1.0}
        said = texts(TM.screen(app))
        for key in ("tm_col_orig_est", "tm_col_completed", "tm_col_story", "tm_kpi_completed", "tm_create_child_tasks"):
            self.assertIn(strings.t(key), said)
        self.assertNotIn(strings.t("tm_col_priority"), said)

    def test_azure_with_testrail_gets_its_tasks(self):
        with mock.patch("engine.fetch_user_task_stats", return_value={"tasks": [dict(self.ROW)]}) as fetch:
            self.be = CompositeBackend(AzureBackend(), object())
            res = B.fetch_task_stats(App("azure_testrail"), iteration_path="S", assignee="m@example.com")
        self.assertEqual((res["tracker"], res["count"], res["total_completed_work"]), ("azure", 1, 1))
        self.assertEqual(fetch.call_args.kwargs["iteration_path"], "S")

    def test_switching_the_backend_drops_the_old_report(self):
        self.calculate()
        self.app.creds = {"backend": "azure"}
        self.be = types.SimpleNamespace(supports=lambda c: False)
        with mock.patch.object(TM.threading, "Thread"):
            TM.screen(self.app)
        self.assertIsNone(self.app._tm_report_result)
        self.assertEqual(self.app._tm_report_user, "")


if __name__ == "__main__":
    unittest.main()
