"""Every email QA Studio sends wears the same frosted-glass look (email_style)."""
import pathlib
import re
import types
import unittest

import auth_email
import email_style as S
import engine as E
from perf import report as perf_report
from perf.models import FailureGroup, LoadProfile, PerfResult, RequestStat

ROOT = pathlib.Path(__file__).resolve().parents[1]
EVIL = "Pay <b>now</b> & \"go\""


def plan():
    row = {"id": "12", "title": EVIL, "priority": 1, "assignee": "Mona <i>", "cases": 3, "hours": 1.5,
           "feature_id": 7, "feature_name": "Pay <u>"}
    return {"project": "P", "plan_name": "Plan <b>", "plan_id": 1, "generated": "30 Dec 2026", "total_stories": 1,
            "total_cases": 3, "total_hours": 1.5, "total_days": 0.2, "hours_per_person": 1.5,
            "hours_per_person_days": 0.2, "effort_mode": True, "avg_minutes_per_case": 5, "stories": [row],
            "workload": [{"name": "Mona <i>", "hours": 1.5, "days": 0.2, "stories": 1}]}


def emails():
    """{name: html} of every email the app itself builds."""
    import regression as R
    import task_manager as TM
    log = [{"tone": "story", "msg": EVIL, "id": "12"}, {"tone": "err", "msg": "x"}]
    task = {"id": 5, "title": EVIL, "parent_title": "S <b>", "state": "Done", "original_estimate": 2.0,
            "completed_work": 1.0}
    perf = PerfResult(scenario_id="s", target="jmeter", samples=9, errors=1, p50_ms=71, p90_ms=177, p95_ms=246,
                      p99_ms=391, throughput_rps=7.9, threshold_pass=False,
                      per_request=[RequestStat(label="GET /a?<b>", samples=9, errors=1)],
                      failures=[FailureGroup(label="GET /a", code="500", message="boom <b>", count=1)])
    return {
        "run": E.build_report_email(
            "Test Case Steps", "Done", {"Created": 1, "Updated": 2, "Skipped": 0, "Failed": 1, "Stories": "1/1",
                                        "Time": "4m 58s"},
            action_items=[{"id": "3", "title": EVIL, "reason": "r"}], skipped_items=[{"id": "4", "title": "t"}],
            per_story=[{"id": "12", "title": EVIL, "total": 3, "ok": 1, "skipped": 1, "err": 1, "secs": 65}],
            plan_url="https://x.test/p", log_lines=log, org="O", project="P"),
        "automation": E.build_automation_report_email(
            "playwright", "1 story generated", {"Stories": 1, "Test cases": 9, "Skipped": 0, "Needs review": 0,
                                                "Proven locators": 4, "Replay passed": "9/9", "Time": "4m 58s"},
            project_dir="C:\\x", git_url="https://x.test/g", git_branch="main", log_lines=log, org="O", project="P"),
        "sprint": E.build_sprint_summary_email({
            "plan_name": EVIL, "iteration": "It", "total_stories": 1, "total_test_cases": 3, "by_state": {"Done": 1},
            "stories": [{"id": 12, "title": EVIL, "state": "Done", "test_cases": 3, "assigned_to": "Mona"}],
            "project": "P", "org": "O"}),
        "ai usage": E.build_ai_usage_email({
            "rows": [{"date": "2026-12-30", "user": "u <b>", "provider": "p", "model": "m", "calls": 1,
                      "input_tokens": 1234567, "output_tokens": 2, "cost_usd": 0.5}],
            "totals": {"calls": 1, "input_tokens": 1234567, "output_tokens": 2, "cost_usd": 0.5},
            "unpriced_calls": 2}),
        "plan": R._plan_html(plan()),
        "tasks": TM._tm_report_html(types.SimpleNamespace(project="P"), {
            "tasks": [task], "count": 1, "total_original_estimate": 2.0, "total_completed_work": 1.0,
            "assignee_name": "Mona <i>"}),
        "performance": perf_report.render_html(perf, LoadProfile(users=2, thresholds={"p95_ms": 100}), email=True),
        "account": auth_email.credentials_email_html(EVIL, "a", "b", "Email", "a@b.co", "Password", "P<w>", "c"),
        "sender test": E.build_notice_email("Sender test", "Email works", "Reports <b> can be sent."),
    }


class EveryEmailIsGlass(unittest.TestCase):
    def test_same_look_in_every_email(self):
        for name, h in emails().items():
            with self.subTest(name):
                self.assertIn(S.OUTER, h)
                self.assertIn(S.PANEL, h)
                self.assertIn("background-image:linear-gradient(135deg", h)
                self.assertIn("<style>" + S.GLASS["CSS"], h)
                self.assertNotIn("text-transform:uppercase", h)
                self.assertNotRegex(h, r"#E9E8EE|#9C9AA6|#9A9EAD")      # the old, paler palette

    def test_text_from_people_is_escaped(self):
        for name, h in emails().items():
            with self.subTest(name):
                self.assertNotRegex(h, r"<b>now|<i>|<u>|<b> can|/a\?<b>|boom <b>|P<w>|Plan <b>|u <b>|S <b>")

    def test_tables_are_balanced(self):
        for name, h in emails().items():
            for tag in ("table", "tr", "td", "div", "span", "a"):
                self.assertEqual(len(re.findall("<%s[ >]" % tag, h)), h.count("</%s>" % tag), (name, tag))

    def test_no_second_design_is_left_in_the_code(self):
        for p in list(ROOT.glob("*.py")) + list((ROOT / "perf").glob("*.py")):
            self.assertNotIn("#E9E8EE", p.read_text(encoding="utf-8"), p.name)
        self.assertNotIn("<h2>QA Studio sender test</h2>", (ROOT / "main.py").read_text(encoding="utf-8"))

    def test_generated_projects_use_the_same_values(self):
        self.assertIs(E._SH_GLASS, S.GLASS)

    def test_supabase_templates_match(self):
        for name, slot in (("confirm_signup", "{{ .ConfirmationURL }}"), ("reset_password", "{{ .Token }}")):
            h = (ROOT / "supabase" / "templates" / (name + ".html")).read_text(encoding="utf-8")
            for part in (S.OUTER, S.PANEL, S.GLASS["BACK_OK"], slot):
                self.assertIn(part, h, name)


class Outlook(unittest.TestCase):
    """Outlook for Windows drops padding on inline elements, inline-block and max-width."""

    def test_every_status_is_a_cell_of_its_own(self):
        h = S.cards([("State %d" % i, i, S.INK, S.GREY_SOFT) for i in range(9)])
        self.assertEqual([r.count("class='card'") for r in h.split("<tr>")[1:]], [5, 4])
        self.assertNotIn("<span", h)
        for n, rows in ((1, [1]), (4, [4]), (6, [6]), (7, [4, 3]), (12, [6, 6]), (13, [5, 5, 3])):
            h = S.cards([("s", 1, S.INK, S.GREY_SOFT)] * n)
            self.assertEqual([r.count("class='card'") for r in h.split("<tr>")[1:]], rows)

    def test_reports_are_wide_and_outlook_gets_a_fixed_width(self):
        for name, h in emails().items():
            wide = name not in ("account", "sender test")       # a few lines each
            self.assertIn("max-width:%dpx" % (S.WIDTH if wide else 520), h, name)
            self.assertIn("<!--[if mso]><table role='presentation' width='%d'"
                          % (S.WIDTH_OUTLOOK if wide else 520), h, name)

    def test_a_pill_keeps_air_around_its_text(self):
        self.assertEqual(S.pill("Done").count("<!--[if mso]>&nbsp;<![endif]-->"), 2)


class Phone(unittest.TestCase):
    """Many phone mail apps drop <style>, so a narrow screen can't depend on a media query."""

    def test_nothing_is_wider_than_a_phone_without_the_style_block(self):
        for name, h in emails().items():
            bare = re.sub(r"<style>.*?</style>|<!--\[if mso\]>.*?<!\[endif\]-->", "", h, flags=re.S)
            with self.subTest(name):
                # 276 is what a 360 px phone leaves inside a panel.
                self.assertLessEqual(max([0] + [int(n) for n in re.findall(r"min-width:(\d+)px", bare)]), 276)
                self.assertNotIn("overflow-x", bare)

    def test_cards_and_numbers_never_get_squeezed(self):
        h = S.cards([("Ready for Release", i, S.INK, S.GREY_SOFT) for i in range(9)])
        self.assertEqual(h.split("<!--[if !mso]>")[1].count("width:50.0%;max-width:196px"), 9)
        self.assertEqual(S.metrics([("A", 1, S.INK, "")] * 4).count("width:50.0%;"), 4)

    def test_a_list_keeps_every_column(self):
        h = S.listing(["Story", ("Cases", "right", 40), ("Status", "left", 60)], ["Group", ["a", "b", "c"]])
        self.assertEqual(h.count("max-width:100%"), 2)         # the titles shrink to a phone's width
        # Gmail drops flex-wrap, and with other providers' accounts calc() too.
        self.assertNotRegex(h, r"flex|calc")
        self.assertEqual([x for x in re.findall(r">(\w+)<", h)], ["Story", "Cases", "Status", "Group", "a", "b", "c"])


class Metrics(unittest.TestCase):
    def test_many_numbers_wrap_so_a_phone_can_show_them(self):
        rows = [r.count("<td") for r in S.metrics([("L%d" % i, i, S.INK, "") for i in range(7)]).split("<![endif]")[0].split("<tr>")[1:]]
        self.assertEqual(rows, [4, 4])
        self.assertEqual(S.metrics([("A", 1, S.INK, "")] * 5).split("<![endif]")[0].count("<tr>"), 1)

    def test_exported_performance_page_keeps_the_page_background(self):
        res = PerfResult(scenario_id="s", target="jmeter", samples=1, errors=0, p50_ms=1, p90_ms=1, p95_ms=1,
                         p99_ms=1, throughput_rps=1, threshold_pass=True)
        page, mail = perf_report.render_html(res), perf_report.render_html(res, email=True)
        self.assertEqual(page.count("background-image"), 1)      # the body's; blobs behind it stay visible
        self.assertEqual(mail.count("background-image"), 2)


if __name__ == "__main__":
    unittest.main()
