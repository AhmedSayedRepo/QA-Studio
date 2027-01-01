"""The HTML report and the email say why a test failed, in plain words: the step's
name, what happened, and QA Studio's verdict (the project waits for it)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import automation_targets as A  # noqa: E402
import engine as E  # noqa: E402
import run_results as R  # noqa: E402
from failure_analysis.generated_tests import conclude  # noqa: E402

NODE = shutil.which("node")
JAVAC, JAVA = shutil.which("javac"), shutil.which("java")

# (what the framework says, what the report says)
PLAIN = [
    ('Error: Could not resolve step k.0.2 ("Add note button"): nothing on the page matches it.',
     '"Add note button" was not found on the page.'),
    ("Error: Could not resolve step file-9d84c8029a10.0.2. Set QA_AI_API_KEY to enable AI healing.",
     "The element this step needs was not found on the page."),
    ("no such element: Unable to locate element: {\"method\":\"css selector\"}\n  (Session info: chrome=1)",
     "The element this step needs was not found on the page."),
    ("AssertionError: Timed out retrying after 12000ms: expected text: Note saved: expected false to equal true\n"
     "    at Context.eval (webpack://x/./cypress/support/healer.js:491:46)", 'The page did not show "Note saved".'),
    ("Error: expected text: Note saved\n\nexpect(received).toBeTruthy()\n\nReceived: false",
     'The page did not show "Note saved".'),
    ("expected text: Note saved expected [true] but found [false]", 'The page did not show "Note saved".'),
    ("expected selected: Fast expected [true] but found [false]", "expected selected: Fast"),
    ("Error: expect(received).toBeTruthy()\n\nReceived: false", "The check in this step did not pass."),
    ("expected [true] but found [false]", "The check in this step did not pass."),
    ("Error: page.goto: net::ERR_CONNECTION_REFUSED at http://127.0.0.1:8099/\nCall log:",
     "The browser could not open the site (ERR_CONNECTION_REFUSED)."),
    ("unknown error: net::ERR_NAME_NOT_RESOLVED\n  (Session info: chrome=1)",
     "The browser could not open the site (ERR_NAME_NOT_RESOLVED)."),
    ("TimeoutError: locator.click: Timeout 30000ms exceeded.\nCall log:\n  - waiting", "This step took longer than 30 seconds."),
    ("Error: Accessibility violations: image-alt (3)", "Accessibility violations: image-alt (3)"),
    ("", ""),
]


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _row(**over):
    return dict({"story": "Notes", "browser": "Chrome", "file": "a", "title": "Adds a note", "data_set": "",
                 "status": "failed", "duration_ms": 5, "steps": ["Step 1 · Open x", 'Step 2 · Click "Add note button"'],
                 "failed_step": 1, "error_type": "Error", "error": PLAIN[0][0], "stack": "", "site_down": "",
                 "screenshot": "", "video": "", "page": []}, **over)


def _run(*tests, **over):
    count = {s: sum(t["status"] == s for t in tests) for s in ("passed", "failed", "skipped", "flaky")}
    return dict({"schema_version": 1, "tool_version": "", "framework": "Playwright", "started_at": "",
                 "duration_ms": 27000, "setup_error": "", "totals": dict(count, total=len(tests)), "env": {},
                 "tests": list(tests)}, **over)


class TempProject(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.said = []

    def cb(self, m, *a):
        self.said.append(m)


class QaStudioSide(TempProject):
    """run_project_tests answers the project with a verdict file while it waits."""
    CHILD = r'''
import json, os, sys, time
out, run = sys.argv[1], sys.argv[2]
token, folder = os.environ["QA_VERDICT_TOKEN"], os.path.dirname(out)
os.makedirs(folder, exist_ok=True)
open(out, "w", encoding="utf-8").write(run)
print("[report] results ready: " + token, flush=True)
path = os.path.join(folder, "qa-studio-verdicts.json")
end = time.time() + 20
while not os.path.exists(path) and time.time() < end: time.sleep(.05)
print("[visual] " + open(path, encoding="utf-8").read(), flush=True)
print("[visual] ide=" + os.environ["QA_IDE"] + " wait=" + os.environ["QA_VERDICT_WAIT"], flush=True)
raise SystemExit(1)
'''

    def go(self, run, target="playwright", **kw):
        os.makedirs(os.path.join(self.dir, "node_modules"), exist_ok=True)
        out = os.path.join(self.dir, *R.RESULT_FILES[target].split("/"))
        with mock.patch.object(E, "_test_command", return_value=[sys.executable, "-c", self.CHILD, out, json.dumps(run)]):
            res = E.run_project_tests(self.dir, target, self.cb, **kw)
        line = next(m for m in self.said if "[visual] {" in m)
        path = os.path.join(os.path.dirname(out), "qa-studio-verdicts.json")
        with open(path, encoding="utf-8") as f:
            return res, json.load(f), line

    def test_the_waiting_project_gets_the_verdicts(self):
        res, sent, line = self.go(_run(_row(status="passed"), _row(error="ReferenceError: x is not defined",
                                                                  error_type="ReferenceError")))
        self.assertIn('"verdict"', line)
        self.assertEqual(list(sent["verdicts"]), ["1"])         # keyed by the test's place in the results
        v = sent["verdicts"]["1"]
        self.assertEqual((v["verdict"], v["label"], v["ai"]), ("test_problem", "Problem in the test", False))
        self.assertTrue(v["why"] and v["next"])
        self.assertEqual(len(res["failures"]), 1)
        self.assertEqual(sum("Adds a note —" in m for m in self.said), 1)     # analysed once, not twice
        self.assertFalse(any("results ready" in m for m in self.said[1:]))

    def test_the_ai_opinion_is_marked(self):
        answer = json.dumps({"verdict": "app_bug", "confidence": "medium", "evidence": "nothing on the page matches it",
                             "reason": "The button is gone.", "advice": "Report it."})
        with mock.patch.object(E, "ai_complete", return_value=answer):
            _, sent, _ = self.go(_run(_row()), ai_triage=True)
        v = sent["verdicts"]["0"]
        self.assertEqual((v["verdict"], v["ai"], v["why"], v["next"]), ("app_bug", True, "The button is gone.", "Report it."))

    def test_a_failed_setup_has_its_own_verdict(self):
        _, sent, _ = self.go(_run(_row(status="skipped"), setup_error="SessionNotCreatedException - no browser"), "cypress")
        self.assertEqual((sent["setup"]["verdict"], sent["verdicts"]), ("environment", {}))

    def test_the_run_is_named_after_the_app(self):
        self.go(_run(_row()))
        self.assertTrue(any("ide=QA Studio" in m for m in self.said), self.said)

    def test_a_stopped_analysis_still_ends(self):
        began = time.monotonic()
        with mock.patch.object(E, "_explain_failures", side_effect=RuntimeError("x")):
            _, sent, _ = self.go(_run(_row()))
        self.assertEqual(sent["verdicts"], {})
        self.assertLess(time.monotonic() - began, 10)

    def test_cypress_that_never_started_because_the_site_is_down(self):
        """Cypress 16.7 stops before any test, so the project writes nothing itself."""
        said = ("Cypress could not verify that this server is running:\n\n  > http://localhost:59999/login\n\n"
                "We are verifying this server because it has been configured as your baseUrl.\n\n"
                "We will try connecting to it 1 more time...\n\nCypress failed to verify that your server is running.\n\n"
                "Please start this server and then run Cypress again.")
        os.makedirs(os.path.join(self.dir, "node_modules"))
        path = os.path.join(self.dir, *R.RESULT_FILES["cypress"].split("/"))
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(_run(_row(title="An earlier run")), f)
        os.utime(path, (1, 1))
        with mock.patch.object(E, "_test_command", return_value=[sys.executable, "-c", "import sys; print(sys.argv[1]); sys.exit(1)", said]):
            res = E.run_project_tests(self.dir, "cypress", self.cb)
        a, = res["failures"]
        end = conclude(a)
        self.assertEqual((end.verdict.value, end.settled), ("environment", True))
        self.assertIn("http://localhost:59999/login", res["results"]["setup_error"])
        self.assertEqual(R.load(self.dir, "cypress")["tests"], [])      # the review and the chat don't show the earlier run

    def test_cypress_counts_tests_not_files(self):
        os.makedirs(os.path.join(self.dir, "node_modules"))
        out = os.path.join(self.dir, *R.RESULT_FILES["cypress"].split("/"))
        child = ("import os,sys;os.makedirs(os.path.dirname(sys.argv[1]),exist_ok=True);"
                 "open(sys.argv[1],'w',encoding='utf-8').write(sys.argv[2]);"
                 "sys.stdout.reconfigure(encoding='utf-8');"
                 "print('     √ Open the help');"
                 "print('  │ ×  story-a.cy.js     00:26        2        1        1        -        - │');"
                 "print('    ×  1 of 1 failed (100%)     00:26        2        1        1        -        -');"
                 "raise SystemExit(1)")
        with mock.patch.object(E, "_test_command",
                               return_value=[sys.executable, "-c", child, out, json.dumps(_run(_row(), _row(status="passed")))]):
            res = E.run_project_tests(self.dir, "cypress", self.cb)
        self.assertEqual(res["summary"], "1 failed · 1 passed (27s)")
        self.assertFalse(any("of 1 failed" in m or "story-a.cy.js" in m for m in self.said[1:]), self.said)
        self.assertTrue(any("Open the help" in m for m in self.said[1:]))


@unittest.skipUnless(NODE, "node is not installed")
class JavaScriptReport(TempProject):
    def setUp(self):
        super().setUp()
        _write(os.path.join(self.dir, "node_modules", "dotenv", "index.js"), "exports.config = () => {};")
        _write(os.path.join(self.dir, "report-mailer.js"), A._report_mailer_js())

    def node(self, script, **env):
        r = subprocess.run([NODE, "-e", "const m = require('./report-mailer.js');" + script], cwd=self.dir,
                           capture_output=True, text=True, encoding="utf-8", timeout=60,
                           env=dict({k: v for k, v in os.environ.items() if not k.startswith("QA_")},
                                    CI="1", OPEN_REPORT="false", **env))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    RUN = ("const x = { title: 'Adds a note', status: 'failed', duration: 5, failIdx: 1, step: 'healer.js:260',"
           " steps: ['Step 1 · Open x', 'Step 2 · Click \"Add note button\"', 'Step 3 · Check'], error: %s, fullError: %s };"
           "const run = { framework: 'Playwright', duration: 9, env: { ide: 'QA Studio' },"
           " stories: [{ name: 'Notes', file: 'a', tests: [{ title: 'ok', status: 'passed' }, x] }] };"
           % (json.dumps(PLAIN[0][0]), json.dumps(PLAIN[0][0])))
    VERDICT = ("x.verdict = { verdict: 'app_bug', label: 'Looks like a bug in the app', ai: true,"
               " why: 'The <b>button</b> is gone.', next: 'Report it.' };")

    def test_errors_are_put_in_plain_words(self):
        out = self.node("console.log(JSON.stringify(%s.map(m.plainError)))" % json.dumps([p[0] for p in PLAIN]))
        self.assertEqual(json.loads(out), [p[1] for p in PLAIN])

    def test_every_report_explains_the_failure(self):
        for page in ("m.buildHtml(run, 'file', 'd.html')", "m.buildHtml(run, 'email')",
                     "require('fs').readFileSync(m.writeDetailed(run, 'out', ''), 'utf8')"):
            html = self.node(self.RUN + self.VERDICT + "console.log(%s)" % page)
            for text in ("Looks like a bug in the app", "AI opinion", "The &lt;b&gt;button&lt;/b&gt; is gone.",
                         "Report it.", "&quot;Add note button&quot; was not found on the page.",
                         "Click &quot;Add note button&quot;", "run from <b>QA Studio</b>"):
                self.assertIn(text, html, page)
            self.assertNotIn("healer.js:260", html, page)
            self.assertNotIn("<b>button</b>", html, page)

    def test_the_email_is_as_wide_as_the_page(self):
        page, mail = (self.node(self.RUN + "console.log(m.buildHtml(run, '%s'))" % mode) for mode in ("file", "email"))
        for html in (page, mail):
            self.assertIn("max-width:1040px", html)
        self.assertNotIn("[if mso]><table", page)
        self.assertIn('<!--[if mso]><table role="presentation" width="920"', mail)     # Outlook for Windows
        self.assertEqual(mail.count("<table"), mail.count("</table>"))

    def test_the_summary_leaves_the_raw_error_to_the_detailed_report(self):
        out = self.node(self.RUN + "console.log(m.buildHtml(run, 'email'))")
        self.assertNotIn("Could not resolve step", out)
        self.assertNotIn("undefined", out)                 # no verdict (run from an IDE): the block is left out
        self.assertIn("Could not resolve step",
                      self.node(self.RUN + "console.log(require('fs').readFileSync(m.writeDetailed(run, 'out', ''), 'utf8'))"))

    def wait(self, answer, token="t0k", secs="3"):
        _write(os.path.join(self.dir, "out", "qa-studio-verdicts.json"), json.dumps(answer))
        return self.node(self.RUN + "m.awaitVerdicts(run, 'out').then(() => console.log(JSON.stringify(x.verdict || null)))",
                         **({"QA_VERDICT_TOKEN": token, "QA_VERDICT_WAIT": secs} if token else {}))

    def test_the_project_takes_the_verdict_of_its_own_run(self):
        v = {"verdict": "app_bug", "label": "L", "ai": False, "why": "w", "next": "n"}
        out = self.wait({"token": "t0k", "verdicts": {"1": v}})
        self.assertIn("[report] results ready: t0k", out)
        self.assertEqual(json.loads(out.splitlines()[-1]), v)

    def test_a_file_of_another_run_is_ignored_and_the_wait_ends(self):
        out = self.wait({"token": "old", "verdicts": {"1": {"label": "L"}}}, secs="1")
        self.assertEqual(out.splitlines()[-1], "null")

    def test_nobody_waits_outside_qa_studio(self):
        began = time.monotonic()
        out = self.wait({"token": "", "verdicts": {"1": {"label": "L"}}}, token="")
        self.assertEqual(out.strip(), "null")
        self.assertLess(time.monotonic() - began, 5)

    def test_every_runner_waits_before_it_writes_the_report(self):
        for js in (A._PW_AFTER_RUN_JS, A._CY_CONFIG, A._CY_RUN_BROWSERS_JS):
            a, b, c = (js.index(s) for s in ("writeResults(run, dir)", "await awaitVerdicts(run, dir)", "writeDetailed(run, dir"))
            self.assertTrue(a < b < c)

    def test_a_missing_element_is_named_and_the_key_is_not_blamed(self):
        for js in (A._PW_HEALER_JS, A._CY_HEALER_JS):
            line = next(l for l in js.splitlines() if "Could not resolve step" in l)
            self.assertIn("named(intent)", line)
            self.assertNotIn("Set QA_AI_API_KEY to enable", js)


@unittest.skipUnless(JAVAC and JAVA, "a JDK is not installed")
class SeleniumReport(TempProject):
    def test_errors_are_put_in_plain_words(self):
        base = os.path.join(self.dir, "com", "x", "tests")
        _write(os.path.join(base, "RunResults.java"), E._sh_run_results("com.x"))
        _write(os.path.join(base, "Main.java"), "package com.x.tests; public class Main { public static void main(String[] a) "
               "throws Exception { for (String s : new String[]{%s}) System.out.write((RunResults.plainError(s) + \"\\n\")"
               ".getBytes(\"UTF-8\")); System.out.flush(); } }" % ", ".join(json.dumps(p[0]) for p in PLAIN))
        r = subprocess.run([JAVAC, "-encoding", "UTF-8", "-d", self.dir, os.path.join(base, "RunResults.java"),
                            os.path.join(base, "Main.java")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([JAVA, "-cp", self.dir, "com.x.tests.Main"], capture_output=True)
        self.assertEqual(r.stdout.decode("utf-8").split("\n")[:-1], [p[1] for p in PLAIN])

    def test_the_report_waits_and_explains(self):
        j = E._sh_report_mailer("com.x")
        a, b, c = (j.index(s) for s in ('RunResults.write(new File("target/qa-studio-run.json")', "awaitVerdicts();",
                                        "File detail = writeDetailed();"))
        self.assertTrue(a < b < c)
        self.assertIn("RunResults.plainError(", j)
        self.assertNotIn("__GLASS", j)


class Glass(unittest.TestCase):
    def test_the_same_glass_in_the_page_and_the_email(self):
        js, java = A._report_mailer_js(), E._sh_report_mailer("com.x")
        for text in (js, java):
            self.assertIn(json.dumps(E._SH_GLASS["PANEL"]), text)
            self.assertIn("backdrop-filter", text)
            self.assertNotIn("__GLASS", text)

    def test_mail_clients_without_transparency_get_solid_colours(self):
        for name in ("PANEL", "OUTER"):
            first, second = [d for d in E._SH_GLASS[name].split(";") if d.startswith("background:")]
            self.assertRegex(first, r"^background:#[0-9A-F]{6}$")
            self.assertIn("rgba(", second)

    def test_the_detailed_page_can_turn_the_glass_off(self):
        self.assertIn("prefers-reduced-transparency", E._SH_DETAIL_CSS)
        self.assertIn("@media print", E._SH_DETAIL_CSS)


if __name__ == "__main__":
    unittest.main()
