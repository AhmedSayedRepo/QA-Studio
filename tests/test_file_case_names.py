"""Ahmed's report called a test-case file a story and showed the app's own id:
"Story file-cc074d194c6f — Imported file: site-cases-20261230-2129.csv"."""
import json
import os
import re
import tempfile
import unittest

import automation_file_source as F
import automation_targets as A
import engine as E
import site_explorer as X
from tests.test_report_verdicts import NODE, JavaScriptReport as _Report

STORY = {"id": "12", "title": "Add notes"}


def table_lines_up(test, html):
    """The headings of "Results by file" stand as the numbers below them: centered, and the time at the end."""
    table = re.search(r"Results by .*?</table>", html, re.S).group(0).rpartition("<table")[2]      # the panel around it is a table too
    heads = [re.search(r"text-align:(\w+)", h).group(1) for h in re.findall(r"<th [^>]*>", table)]
    test.assertEqual(heads, ["left", "center", "center", "center", "right"])
    for row in re.findall(r"<tr><td .*?</tr>", table, re.S):
        test.assertEqual([(re.search(r'align="(\w+)"', c) or [0, "left"])[1] for c in re.findall(r"<td [^>]*>", row)], heads)


def saved(*sources):
    """The payload of a file the exploration wrote for rules from these sources."""
    cases = [{"title": "Case %d" % i, "steps": [{"action": "Open http://x/", "expected": ""}, {"action": "Click", "expected": "ok"}],
              "rule": "%s: a rule" % s if s else "", "source": s} for i, s in enumerate(sources)]
    with tempfile.TemporaryDirectory() as d:
        path = X.save(d, cases)
        return os.path.basename(path), F.load_stories_payload(path)


class Names(unittest.TestCase):
    def test_a_file_goes_by_its_name_and_a_story_keeps_its_number(self):
        self.assertEqual(E.story_name(STORY), "Story 12 — Add notes")
        self.assertEqual(E.story_name(STORY, " · "), "Story 12 · Add notes")
        name, payload = saved("", "")
        self.assertEqual(E.story_name(payload[0]["story"]), name)

    def test_cases_from_a_brd_go_by_the_brd(self):
        for sources, want in ((("BRD notes.pdf", "BRD notes.pdf"), "BRD notes.pdf"), (("A.docx", "", "B.pdf"), "A.docx, B.pdf"),
                              (("SHOP-1", "B.pdf"), None), (("a.pdf", "b.pdf", "c.pdf", "d.pdf"), None)):
            name, payload = saved(*sources)
            self.assertEqual(payload[0]["story"]["title"], want or name)
            self.assertNotIn("rule_source", json.dumps(payload))

    def test_counts(self):
        payload = saved("B.pdf")[1]
        self.assertEqual(E.story_count(payload), ("Files", 1, "1 file"))
        self.assertEqual(E.story_count([{"story": STORY}] * 2), ("Stories", 2, "2 stories"))
        self.assertEqual(E.story_count([]), ("Stories", 0, "0 stories"))
        mail = E.build_automation_report_email("playwright", "1 file generated", {"Files": 1, "Test cases": 3}, None, "", "", "")
        self.assertIn("1 file automated", mail)
        self.assertNotIn("No stories", mail)

    def test_the_banner_counts_files_as_files(self):
        import automation, flet as ft, strings, types
        for kind, word in (("generated", "Stories: 1"), ("generated_file", "Files: 1")):
            box = automation._result_banner_content(types.SimpleNamespace(_auto_result=(kind, "1"), _auto_running=False))
            self.assertIn(word, box.content.controls[1].value)
            self.assertEqual(box.content.controls[0].icon, ft.Icons.CHECK_CIRCLE)
        for lang in ("en", "ar", "fr", "tr", "es", "de", "nl"):
            for key in ("auto_result_generated", "auto_result_generated_file", "auto_keep_log", "auto_regen_log"):
                self.assertNotIn("(s)", strings._STRINGS[lang][key])
                self.assertNotIn("(ies)", strings._STRINGS[lang][key])

    def test_the_generated_tests_carry_the_name(self):
        story = saved("BRD.pdf")[1][0]["story"]
        case = {"title": "Help", "bucket": 3, "intents": [], "tc": {}, "ctype": "interaction", "page_context": "app"}
        for text in (A._pw_spec(story, [case], None, {})[0], A._cy_spec(story, [case], None, {})[0],
                     E.generate_selfhealing_test_class(story, [case], "p")[0]):
            self.assertIn('"BRD.pdf"', text)
            self.assertNotIn("Story file-", text)
            self.assertNotIn("Imported file", text)
        self.assertIn('"Story 12 \\u2014 Add notes"', A._pw_spec(STORY, [case], None, {})[0])


class SeleniumReport(unittest.TestCase):
    def test_the_numbers_stand_under_their_headings(self):
        java = E._sh_report_mailer("p")
        self.assertIn('mid = TH.replace("text-align:left", "text-align:center")', java)
        for name in ("Passed", "Failed", "Skipped"):
            self.assertIn('+ mid + ">%s</th>' % name, java)


@unittest.skipUnless(NODE, "node is not installed")
class Report(_Report):
    def pages(self, *names, tests="{ title: 'ok', status: 'passed' }"):
        run = ("const run = { framework: 'Playwright', duration: 9, env: {}, stories: %s.map((name) => ({ name, file: 'a', tests: [%s] })) };"
               % (json.dumps(names), tests))
        return [re.sub(r"<style>.*?</style>", "", self.node(run + "console.log(%s)" % page), flags=re.S) for page in (
            "m.buildHtml(run, 'file', 'd.html')", "m.buildHtml(run, 'email')", "require('fs').readFileSync(m.writeDetailed(run, 'out', ''), 'utf8')")]

    def test_a_file_a_story_and_both(self):
        for names, count, by in ((["BRD.pdf"], "1 file", "Results by file"), (["Story 1 — A", "Story 2 — B"], "2 stories", "Results by story"),
                                 (["Story 1 — A", "x.csv"], "1 story, 1 file", "Results by story or file")):
            page, mail, detail = self.pages(*names)
            for html in (page, mail, detail):
                self.assertIn(count, html)
            for html in (page, mail):
                self.assertIn(by + "<", html)
        self.assertNotIn("tory", self.pages("BRD.pdf")[0])

    def test_the_numbers_stand_under_their_headings(self):
        for html in self.pages("BRD.pdf", "ملف الحالات.csv")[:2]:
            table_lines_up(self, html)

    def test_the_script_of_a_file_is_not_named(self):
        """The small line under the BRD's name was "story-file73d6f41adac5.spec.js"."""
        for name, file, shown in (("BRD.pdf", "story-file73d6f41adac5.spec.js", False), ("BRD.pdf", "cypress/e2e/story-file73d6f41adac5.cy.js", False),
                                  ("BRD.pdf", "tests\\story-file73d6f41adac5.spec.js", False),
                                  ("Story 12 — A", "story-12.spec.js", True), ("Mine", "login.spec.js", True)):
            run = ("const run = { framework: 'Playwright', duration: 9, env: {}, stories: [{ name: %s, file: %s, site: 'x.test', tests: [{ title: 'ok', status: 'passed' }] }] };"
                   % (json.dumps(name), json.dumps(file)))
            for page in ("m.buildHtml(run, 'file', 'd.html')", "m.buildHtml(run, 'email')", "require('fs').readFileSync(m.writeDetailed(run, 'out', ''), 'utf8')"):
                html = self.node(run + "console.log(%s)" % page)
                self.assertIn("x.test", self.node(run + "console.log(m.buildHtml(run, 'file', 'd.html'))"))
                self.assertEqual("story-file" in html, False)
                if "buildHtml" in page:
                    self.assertEqual(file in html, shown, page)

    def test_one_test_reads_right(self):
        for status, want in (("passed", "The test passed"), ("failed", "The test failed"), ("skipped", "The test didn't run")):
            for html in self.pages("BRD.pdf", tests="{ title: 'ok', status: '%s', error: 'x' }" % status):
                self.assertIn(want, html)
                self.assertNotIn("1 tests", html)
        self.assertIn("All 2 tests passed", self.pages("a.csv", "b.csv")[0])


for _name in [n for n in dir(_Report) if n.startswith("test_")]:       # only its helpers are wanted here
    setattr(Report, _name, None)


if __name__ == "__main__":
    unittest.main()
