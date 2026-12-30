"""One results file (qa-studio-run.json) with the same shape from Playwright,
Cypress and Selenium, and the reader that loads it back (run_results.py)."""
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

NODE = shutil.which("node")
JAVAC, JAVA = shutil.which("javac"), shutil.which("java")

TEST_KEYS = {"story", "browser", "file", "title", "data_set", "status", "duration_ms", "steps",
             "failed_step", "error_type", "error", "stack", "site_down", "screenshot", "video", "page"}
RUN_KEYS = {"schema_version", "tool_version", "framework", "started_at", "duration_ms",
            "setup_error", "totals", "env", "tests"}


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _node(cwd, script):
    r = subprocess.run([NODE, "-e", script], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       timeout=60, env=dict(os.environ, CI="1", OPEN_REPORT="false"))
    assert r.returncode == 0, r.stderr or r.stdout
    return r.stdout


def _run(**test):
    t = {"story": "Login", "browser": "Chrome", "file": "login.spec.js", "title": "Signs in",
         "data_set": "", "status": "failed", "duration_ms": 12, "steps": ["Step 1 · Open", "Step 2 · Sign in"],
         "failed_step": 1, "error_type": "TimeoutError", "error": "TimeoutError: no button", "stack": "at x",
         "site_down": "", "screenshot": "", "video": ""}
    t.update(test)
    return {"schema_version": 1, "tool_version": "4.2.3", "framework": "Playwright",
            "started_at": "2026-12-28T15:00:00.000Z", "duration_ms": 50, "setup_error": "",
            "totals": {"total": 1, "passed": 0, "failed": 1, "skipped": 0, "flaky": 0},
            "env": {"browser": "Chrome"}, "tests": [t]}


class TempProject(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def save(self, data, target="playwright"):
        path = os.path.join(self.dir, *R.RESULT_FILES[target].split("/"))
        _write(path, data if isinstance(data, str) else json.dumps(data))
        return path


class Reader(TempProject):
    def test_loads_a_run_of_every_framework(self):
        for target in ("playwright", "cypress", "selenium"):
            self.save(_run(title=target), target)
            self.assertEqual(R.load(self.dir, target)["tests"][0]["title"], target)

    def test_no_file_is_none(self):
        self.assertIsNone(R.load(self.dir, "playwright"))

    def test_a_file_older_than_the_run_is_ignored(self):
        path = self.save(_run())
        os.utime(path, (1000, 1000))
        self.assertIsNone(R.load(self.dir, "playwright", since=time.time() - 5))
        self.assertIsNotNone(R.load(self.dir, "playwright"))

    def test_broken_or_unknown_files_are_none(self):
        for bad in ("{not json", "[]", json.dumps(dict(_run(), schema_version=99)),
                    json.dumps(dict(_run(), tests="x")), "[" * 200000):
            self.save(bad)
            self.assertIsNone(R.load(self.dir, "playwright"), bad[:40])

    def test_an_oversized_file_is_none(self):
        self.save(_run())
        with mock.patch.object(R, "MAX_BYTES", 10):
            self.assertIsNone(R.load(self.dir, "playwright"))

    def test_secrets_are_masked(self):
        self.save(_run(error='password=hunter2 failed', stack="Authorization: Bearer abc.def",
                       steps=["Step 1 · Type Pa55word!"]))
        t = R.load(self.dir, "playwright", secrets=("Pa55word!",))["tests"][0]
        text = json.dumps(t)
        for secret in ("hunter2", "abc.def", "Pa55word!"):
            self.assertNotIn(secret, text)

    def test_wrong_types_become_safe_defaults(self):
        self.save(_run(status="exploded", steps="x", failed_step="one", duration_ms="fast", title=None, error=5))
        t = R.load(self.dir, "playwright")["tests"][0]
        self.assertEqual(set(t), TEST_KEYS)
        self.assertEqual((t["status"], t["steps"], t["failed_step"], t["duration_ms"], t["title"], t["error"]),
                         ("unknown", [], None, 0, "", ""))

    def test_artifacts_must_be_inside_the_project(self):
        _write(os.path.join(self.dir, "shots", "a.png"), "png")
        outside = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        outside.close()
        self.addCleanup(os.unlink, outside.name)
        for value, kept in (("shots/a.png", "shots/a.png"), ("../../etc/passwd", ""), (outside.name, ""),
                            ("shots/missing.png", ""), ("shots/\0.png", "")):
            self.save(_run(screenshot=value))
            self.assertEqual(R.load(self.dir, "playwright")["tests"][0]["screenshot"], kept, value)

    def test_network_and_absolute_paths_never_reach_the_file_system(self):
        # On Windows, resolving \\\\host\\share\\x.png already connects to that host.
        for value in (r"\\host\share\x.png", "//host/share/x.png", r"\\?\UNC\host\x.png", r"C:\x.png", "C:x.png",
                      "/etc/passwd", r"shots\..\..\x.png", "../x.png"):
            self.save(_run(screenshot=value))
            with mock.patch.object(R.os.path, "realpath", side_effect=AssertionError("resolved " + value)):
                self.assertEqual(R.load(self.dir, "playwright")["tests"][0]["screenshot"], "", value)

    def test_an_overlong_field_is_left_out_whole(self):
        self.save(_run(error="x" * (R.MAX_FIELD + 1), title="y" * R.MAX_FIELD))
        t = R.load(self.dir, "playwright")["tests"][0]
        self.assertEqual(t["error"], R.OMITTED)
        self.assertTrue(t["title"].startswith("yyy"))

    def test_a_hostile_file_cannot_hang_the_app(self):
        run = _run()
        run["tests"] = [_run(error="eyJ-" * (R.MAX_FIELD // 4))["tests"][0]] * 3000
        self.save(run)
        began = time.monotonic()
        with mock.patch.object(R, "MAX_SECONDS", 1):
            self.assertEqual(len(R.load(self.dir, "playwright")["tests"]), 3000)
        self.assertLess(time.monotonic() - began, 6)

    @unittest.skipUnless(hasattr(os, "symlink") and os.name != "nt", "needs symlinks")
    def test_a_link_out_of_the_project_is_dropped(self):
        os.symlink("/etc/passwd", os.path.join(self.dir, "shot.png"))
        self.save(_run(screenshot="shot.png"))
        self.assertEqual(R.load(self.dir, "playwright")["tests"][0]["screenshot"], "")

    def test_failures_lists_only_failed_tests(self):
        run = _run()
        run["tests"] = [_run(title=s, status=s)["tests"][0] for s in ("passed", "failed", "flaky", "skipped")]
        self.save(run)
        self.assertEqual([t["title"] for t in R.failures(R.load(self.dir, "playwright"))], ["failed"])
        self.assertEqual(R.failures(None), [])


@unittest.skipUnless(NODE, "node is not installed")
class JavaScriptWriters(TempProject):
    def setUp(self):
        super().setUp()
        _write(os.path.join(self.dir, "node_modules", "dotenv", "index.js"), "exports.config = () => {};")
        _write(os.path.join(self.dir, "support", "report-mailer.js"), A._report_mailer_js())
        _write(os.path.join(self.dir, "support", "after-run.js"), A._PW_AFTER_RUN_JS)
        _write(os.path.join(self.dir, "tests", "login.spec.js"), "")
        _write(os.path.join(self.dir, "test-results", "shot.png"), "png")

    def raw(self, target):
        with open(os.path.join(self.dir, *R.RESULT_FILES[target].split("/")), encoding="utf-8") as f:
            return json.load(f)

    def test_playwright_reporter_writes_the_results(self):
        _node(self.dir, r"""
const AfterRun = require('./support/after-run.js'); const path = require('path');
const file = path.resolve('tests/login.spec.js');
const project = { name: 'Chrome' };
const parent = { type: 'describe', title: 'Login', parent: { type: 'file', title: 'login.spec.js' }, project: () => project };
const mk = (title, outcome) => ({ title, parent, location: { file }, annotations: [], outcome: () => outcome });
const ok = mk('Opens', 'expected'), bad = mk('Signs in', 'unexpected'), late = mk('Retries', 'flaky');
const a = new AfterRun();
a.onBegin({ projects: [{ name: 'Chrome', use: {} }] }, { allTests: () => [ok, bad, late] });
a.onTestEnd(ok, { duration: 5, steps: [] });
a.onTestEnd(late, { duration: 6, steps: [] });
a.onTestEnd(bad, { duration: 7, attachments: [{ name: 'screenshot', path: path.resolve('test-results/shot.png') }],
  steps: [{ category: 'test.step', title: 'Step 1 · Open' }, { category: 'test.step', title: 'Step 2 · Click', error: {} },
          { category: 'test.step', title: 'Step 3 · Check' }],
  error: { message: '\u001b[31mTimeoutError: locator.click: no button\u001b[0m\nsecond line', stack: 'x\n    at f (a.js:1:2)' } });
a.onEnd({ duration: 20 }).catch((e) => { console.error(e); process.exit(1); });
""")
        raw = self.raw("playwright")
        self.assertEqual(set(raw), RUN_KEYS)
        self.assertEqual(raw["totals"], {"total": 3, "passed": 2, "failed": 1, "skipped": 0, "flaky": 1})
        self.assertNotIn("host", raw["env"])
        t = raw["tests"][1]
        self.assertEqual(set(t), TEST_KEYS)
        self.assertEqual((t["story"], t["browser"], t["title"], t["status"]), ("Login", "Chrome", "Signs in", "failed"))
        self.assertEqual((t["failed_step"], t["error_type"], t["screenshot"]),
                         (1, "TimeoutError", "test-results/shot.png"))
        self.assertIn("second line", t["error"])
        self.assertIsNone(raw["tests"][0]["failed_step"])
        self.assertEqual(R.load(self.dir, "playwright")["tests"][1]["screenshot"], "test-results/shot.png")

    def test_cypress_failure_points_at_the_last_step(self):
        # Cypress records no index: the last step it reached is the one that failed.
        _node(self.dir, r"""
const m = require('./support/report-mailer.js');
m.writeResults({ framework: 'Cypress', startedAt: 0, duration: 3, env: { browser: 'Electron', host: 'pc' }, stories: [
  { name: 'Login · Edge', story: 'Login', browser: 'Edge', file: 'a.cy.js', tests: [
    { title: 'T', status: 'failed', duration: 1, steps: ['Step 1', 'Step 2'], fullError: 'AssertionError: no' }] },
  { name: 'Cart', file: 'b.cy.js', tests: [{ title: 'U', status: 'passed', duration: 1 }] }] }, 'cypress/reports');
""")
        raw = self.raw("cypress")
        first, second = raw["tests"]
        self.assertEqual((first["story"], first["browser"], first["failed_step"], first["error_type"]),
                         ("Login", "Edge", 1, "AssertionError"))
        self.assertEqual((second["story"], second["browser"]), ("Cart", "Electron"))

    def test_every_cypress_run_writes_the_results(self):
        self.assertIn("writeResults(run, dir)", A._CY_CONFIG)
        self.assertIn("writeResults(run, dir)", A._CY_RUN_BROWSERS_JS)


@unittest.skipUnless(JAVAC and JAVA, "a JDK is not installed")
class SeleniumWriter(TempProject):
    def test_json_is_valid_whatever_the_text(self):
        src = E._sh_run_results("com.x")
        base = os.path.join(self.dir, "com", "x", "tests")
        _write(os.path.join(base, "RunResults.java"), src)
        _write(os.path.join(base, "Main.java"), r'''package com.x.tests;
import java.util.*;
public class Main { public static void main(String[] a) {
  Map<String, Object> t = new LinkedHashMap<>();
  t.put("title", "q\" b\\ n\n tab\t ctl\u0001 \u0639\u0631\u0628\u064a \uD83D\uDE00 lone\uD800");
  t.put("failed_step", null); t.put("n", 12L); t.put("b", true);
  t.put("steps", Arrays.asList("Step 1", "Step 2"));
  t.put("shot", RunResults.relative(new java.io.File("target/a.png").getAbsolutePath()));
  t.put("away", RunResults.relative(new java.io.File("..", "b.png").getAbsolutePath()));
  t.put("type", RunResults.errorType("org.openqa.selenium.TimeoutException"));
  RunResults.write(new java.io.File("target/qa-studio-run.json"), t);
} }''')
        env = dict(os.environ)
        r = subprocess.run([JAVAC, "-encoding", "UTF-8", "-d", self.dir,
                            os.path.join(base, "RunResults.java"), os.path.join(base, "Main.java")],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([JAVA, "-cp", self.dir, "com.x.tests.Main"], cwd=self.dir, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.dir, "target", "qa-studio-run.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["title"][:22], 'q" b\\ n\n tab\t ctl\x01 عربي'[:22])
        self.assertIn("😀", d["title"])
        self.assertEqual((d["failed_step"], d["n"], d["b"], d["steps"]), (None, 12, True, ["Step 1", "Step 2"]))
        self.assertEqual((d["shot"], d["away"], d["type"]), ("target/a.png", "", "TimeoutException"))

    def test_report_mailer_fills_every_field(self):
        j = E._sh_report_mailer("com.x")
        self.assertIn('RunResults.write(new File("target/qa-studio-run.json")', j)
        for key in TEST_KEYS | RUN_KEYS:
            self.assertIn('.put("%s"' % key, j)


class RunProjectTests(TempProject):
    def _go(self, script):
        with mock.patch.object(E, "_test_command", return_value=[sys.executable, "-c", script]), \
                mock.patch("automation_targets.install_dependencies"):
            os.makedirs(os.path.join(self.dir, "node_modules"), exist_ok=True)
            return E.run_project_tests(self.dir, "playwright")

    def test_returns_the_results_of_this_run(self):
        path = os.path.join(self.dir, *R.RESULT_FILES["playwright"].split("/"))
        os.makedirs(os.path.dirname(path))
        res = self._go("open(%r,'w').write(%r); print('1 failed'); raise SystemExit(1)" % (path, json.dumps(_run())))
        self.assertEqual((res["ran"], res["code"], res["summary"]), (True, 1, "1 failed (0s)"))
        self.assertEqual(res["results"]["totals"]["failed"], 1)

    def test_an_earlier_runs_file_is_not_returned(self):
        os.utime(self.save(_run()), (1000, 1000))
        self.assertIsNone(self._go("print('1 passed')")["results"])

    def test_ci_keeps_the_selenium_results(self):
        self.assertIn(R.RESULT_FILES["selenium"], E._CI_ARTIFACTS["selenium"])


if __name__ == "__main__":
    unittest.main()
