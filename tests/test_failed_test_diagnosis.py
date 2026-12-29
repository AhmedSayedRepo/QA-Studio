"""Why a generated test failed, from rules alone (no AI, no network).

The Playwright and Selenium messages are copied from real runs (Playwright
1.63, Chrome 159); the Cypress ones follow Cypress's documented wording."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import engine as E  # noqa: E402
import run_results as R  # noqa: E402
from failure_analysis import read_analyses, serialize_analyses  # noqa: E402
from failure_analysis.generated_tests import conclude, diagnose_run  # noqa: E402
from failure_analysis.models import AnalysisResult, FailureCategory as C, Verdict as V  # noqa: E402

PW, CY, SE = "Playwright", "Cypress", "Selenium"
CALL = "\nCall log:\n  - waiting for getByRole('button', { name: 'Buy' })\n"
COVERED = ("TimeoutError: locator.click: Timeout 1200ms exceeded.\nCall log:\n  - waiting for locator('#c')\n"
           "    - locator resolved to <button id=\"c\">Cov</button>\n  - attempting click action\n"
           "      - <div></div> intercepts pointer events\n")
SESSION = "\n  (Session info: chrome=159.0.8154.112)"


def failed(error="", **kw):
    t = {"story": "Checkout", "browser": "Chrome", "file": "a.spec.js", "title": "Pays", "data_set": "",
         "status": "failed", "duration_ms": 9, "steps": ["Step 1 · Open", "Step 2 · Pay"], "failed_step": 1,
         "error_type": error.split(":")[0] if error.split(":")[0].endswith("Error") else "",
         "error": error, "stack": "", "site_down": "", "screenshot": "", "video": ""}
    t.update(kw)
    return t


def java(cls, message, **kw):
    return failed(message, error_type=cls.rsplit(".", 1)[-1], stack=cls + "\n    at com.x.Story.tc(Story.java:9)", **kw)


def run(framework, *tests, **kw):
    return dict({"framework": framework, "started_at": "2026-12-28T15:00:00.000Z", "setup_error": "",
                 "tests": list(tests)}, **kw)


class Quiet(unittest.TestCase):
    def setUp(self):
        sink = mock.patch("diag_log.log")
        sink.start()
        self.addCleanup(sink.stop)

    def one(self, framework, test):
        found = diagnose_run(run(framework, test))
        self.assertEqual(len(found), 1)
        return found[0]

    def check(self, framework, test, category, verdict, settled):
        a = self.one(framework, test)
        end = conclude(a)
        self.assertIn(category, [r.category for r in a.results], test["error"])
        self.assertEqual((end.verdict, end.settled), (verdict, settled), test["error"])
        return a, end


class Rules(Quiet):
    def test_environment(self):
        se = "org.openqa.selenium."
        for fw, t, cat in (
                (PW, failed("Error: page.goto: net::ERR_NAME_NOT_RESOLVED at http://x.invalid/\nCall log:\n"), C.NETWORK),
                (SE, java(se + "WebDriverException", "unknown error: net::ERR_CONNECTION_REFUSED" + SESSION), C.NETWORK),
                (CY, failed("CypressError: `cy.visit()` failed trying to load:\n\nhttp://x/\n\nWe received this error at "
                            "the network level:\n\n  > Error: connect ECONNREFUSED 127.0.0.1:9"), C.NETWORK),
                (PW, failed("Error: browserType.launch: Executable doesn't exist at /x/chrome"), C.ENVIRONMENT),
                (SE, java(se + "SessionNotCreatedException", "session not created: version"), C.ENVIRONMENT),
                (SE, java("java.lang.IllegalStateException", "[grid] unknown GRID 'x'"), C.ENVIRONMENT),
                (PW, failed("Error: APP_PASS is not set: add it to .env (copy .env.example)"), C.AUTHENTICATION),
                (SE, java("java.lang.IllegalStateException", "APP_USER is not set: add it to the run"), C.AUTHENTICATION),
                (CY, failed("Error: OTP_SECRET is not set: add the authenticator secret (Base32) to .env."),
                 C.AUTHENTICATION)):
            with self.subTest(t["error"][:60]):
                self.check(fw, t, cat, V.ENVIRONMENT, True)

    def test_problem_in_the_test_itself(self):
        se = "org.openqa.selenium."
        for fw, t, cat in (
                (PW, failed("Error: locator.click: Error: strict mode violation: getByRole('button') resolved to 2 "
                            "elements:\n    1) <button>"), C.LOCATOR),
                (PW, failed('Error: locator.click: Unexpected token "" while parsing css selector "div[[".'), C.LOCATOR),
                (SE, java(se + "InvalidSelectorException", "invalid selector: An invalid"), C.LOCATOR),
                (SE, java(se + "StaleElementReferenceException", "stale element reference: gone"), C.LOCATOR),
                (PW, failed("ReferenceError: nope is not defined"), C.TEST_CODE),
                (PW, failed("TypeError: Cannot read properties of null (reading 'y')"), C.TEST_CODE),
                (SE, java("java.lang.NullPointerException", "Cannot invoke"), C.TEST_CODE)):
            with self.subTest(t["error"][:60]):
                self.check(fw, t, cat, V.TEST_PROBLEM, True)

    def test_a_failed_check_points_at_the_app_but_is_not_settled(self):
        for fw, t in (
                (PW, failed('Error: expect(locator).toHaveText(expected) failed\n\nExpected: "Total 500"\n'
                            'Received: "Total 100"')),
                (PW, failed("Error: expected text: Total 500\n\nexpect(received).toBeTruthy()\n\nReceived: false")),
                (SE, java("java.lang.AssertionError", "expected text: Total 500 expected [true] but found [false]")),
                (CY, failed("AssertionError: Timed out retrying after 4000ms: expected 'a' to equal 'b'"))):
            with self.subTest(t["error"][:60]):
                self.check(fw, t, C.ASSERTION, V.APP_BUG, False)

    def test_an_error_thrown_by_the_app_is_an_app_bug(self):
        t = failed("TypeError: The following error originated from your application code, not from Cypress.\n\n  > boom")
        a, _ = self.check(CY, t, C.APPLICATION, V.APP_BUG, True)
        self.assertNotIn(C.TEST_CODE, [r.category for r in a.results])

    def test_site_down_label_alone_is_not_settled(self):
        # The label is read from the page's text, so the page could cause it.
        down = "the server answered 503 Service Unavailable"
        self.check(PW, failed("Error: expect(locator).toBeVisible() failed", site_down=down),
                   C.ENVIRONMENT, V.ENVIRONMENT, False)
        self.check(PW, failed("Error: page.goto: net::ERR_CONNECTION_REFUSED at http://x/", site_down=down),
                   C.ENVIRONMENT, V.ENVIRONMENT, True)

    def test_a_server_error_may_be_an_app_bug(self):
        self.check(PW, failed("Error: x", site_down="the server answered 500 Internal Server Error"),
                   C.BACKEND, V.APP_BUG, False)

    def test_a_missing_element_is_never_blamed_on_the_test(self):
        # A button that is gone is either a changed page or a real bug: rules can't tell.
        for fw, t in (
                (PW, failed("TimeoutError: locator.click: Timeout 1200ms exceeded." + CALL)),
                (PW, failed("Error: Could not resolve step pay. Set QA_AI_API_KEY to enable AI healing.")),
                (SE, java("org.openqa.selenium.NoSuchElementException", "no such element: Unable to locate" + SESSION)),
                (SE, java("java.lang.AssertionError", "Menu item 'Edit' was not found")),
                (CY, failed("AssertionError: Timed out retrying after 4000ms: Expected to find element: `#pay`, but "
                            "never found it.")),
                (PW, failed(COVERED))):
            with self.subTest(t["error"][:60]):
                a, _ = self.check(fw, t, C.LOCATOR, V.UNKNOWN, False)
                self.assertNotIn(C.ASSERTION, [r.category for r in a.results])

    def test_covered_and_missing_are_explained_differently(self):
        covered = conclude(self.one(PW, failed(COVERED))).explanation
        missing = conclude(self.one(PW, failed("TimeoutError: locator.click: Timeout 1ms exceeded." + CALL))).explanation
        self.assertIn("covered", covered)
        self.assertNotIn("covered", missing)

    def test_timeouts(self):
        for fw, t in ((PW, failed("Test timeout of 1500ms exceeded.")),
                      (SE, java("org.openqa.selenium.TimeoutException", "Expected condition failed"))):
            self.check(fw, t, C.TIMEOUT, V.UNKNOWN, False)

    def test_page_text_inside_a_message_cannot_steer_the_verdict(self):
        for text in ("net::ERR_NAME_NOT_RESOLVED", "Error: page.goto: net::ERR_NAME_NOT_RESOLVED at x",
                     "strict mode violation", "APP_PASS is not set: add it to .env",
                     "The following error originated from your test code"):
            t = failed('Error: expect(locator).toHaveText(expected) failed\n\nExpected: "Hi"\nReceived: "%s"' % text)
            self.check(PW, t, C.ASSERTION, V.APP_BUG, False)

    def test_gaps_found_by_the_corpus(self):
        self.check(PW, failed("Error: locator.click: SyntaxError: Failed to execute 'evaluate' on 'Document': "
                              "The string '//li[' is not a valid XPath expression."), C.LOCATOR, V.TEST_PROBLEM, True)
        self.check(PW, failed("Error: locator.click: Target page, context or browser has been closed"),
                   C.ENVIRONMENT, V.ENVIRONMENT, False)
        self.check(PW, failed('TimeoutError: page.goto: Timeout 2500ms exceeded.\nCall log:\n  - navigating to "x"'),
                   C.NETWORK, V.ENVIRONMENT, False)

    def test_unrecognised_errors_stay_unknown(self):
        for t in (failed("Error: something else"), failed("")):
            self.check(PW, t, C.UNKNOWN, V.UNKNOWN, False)


class Corpus(Quiet):
    """50 real failures with a known cause (tests/failure_corpus)."""

    def setUp(self):
        import json
        super().setUp()
        here = os.path.join(ROOT, "tests", "failure_corpus")
        with open(os.path.join(here, "run.json"), encoding="utf-8") as f:
            found = diagnose_run(json.load(f))
        with open(os.path.join(here, "labels.json"), encoding="utf-8") as f:
            labels = json.load(f)
        self.rows = [(labels[a.context.test_name.split()[0]], conclude(a)) for a in found]

    def test_every_case_is_there(self):
        self.assertEqual(len(self.rows), 50)

    def test_a_settled_verdict_is_never_wrong(self):
        self.assertEqual([x["cause"] for x, end in self.rows if end.settled and end.verdict.value != x["verdict"]], [])

    def test_an_app_bug_is_never_called_something_else(self):
        self.assertEqual([x["cause"] for x, end in self.rows
                          if x["verdict"] == "app_bug" and end.verdict not in (V.APP_BUG, V.UNKNOWN)], [])

    def test_rules_settle_at_least_what_they_did(self):
        self.assertGreaterEqual(sum(end.settled for _, end in self.rows), 12)


class Diagnosis(Quiet):
    def test_only_failed_tests_and_their_facts(self):
        a, = diagnose_run(run(PW, failed(status="passed"), failed(status="flaky"),
                              failed("Error: x", screenshot="test-results/a.png")))
        ctx = a.context
        self.assertEqual((ctx.test_name, ctx.test_step_id, ctx.action), ("Pays", "2", "Step 2 · Pay"))
        self.assertIn("test-results/a.png", [e.reference for e in ctx.evidence])
        self.assertEqual({x.name: x.value for x in ctx.runtime}["story"], "Checkout")

    def test_a_failed_setup_is_diagnosed_when_every_test_was_skipped(self):
        a, = diagnose_run(run(SE, failed(status="skipped"), setup_error="Chrome: WebDriverException - unknown error: "
                              "net::ERR_NAME_NOT_RESOLVED (Command: [x])"))
        self.assertEqual(conclude(a).verdict, V.ENVIRONMENT)

    def test_nothing_to_diagnose(self):
        self.assertEqual(diagnose_run(None), ())
        self.assertEqual(diagnose_run(run(PW)), ())

    def test_failures_are_capped(self):
        with mock.patch("failure_analysis.generated_tests.MAX_FAILURES", 3):
            self.assertEqual(len(diagnose_run(run(PW, *[failed("Error: x")] * 9))), 3)

    def test_hostile_messages_are_quick(self):
        import time
        began = time.monotonic()
        for text in ("\n" * 4000, " " * 4000, '"' * 4000, "x: " * 1300, "- <" * 1300, "a.b" * 1300):
            for kind in ("TimeoutError", "AssertionError", ""):
                diagnose_run(run(CY, failed(text, error_type=kind), failed("CypressError: cy.visit() failed" + text)))
                diagnose_run(run(SE, failed(text, stack=text), setup_error=text))
        self.assertLess(time.monotonic() - began, 5)

    def test_secrets_are_masked(self):
        a = diagnose_run(run(PW, failed("Error: typed s3cr3t!")), secrets=("s3cr3t!",))
        self.assertNotIn("s3cr3t!", str(serialize_analyses(a)))

    def test_verdict_survives_saving(self):
        a = diagnose_run(run(PW, failed("ReferenceError: x is not defined")))
        self.assertEqual(conclude(read_analyses(serialize_analyses(a))[0]).verdict, V.TEST_PROBLEM)

    def test_older_records_without_a_verdict_still_load(self):
        data = serialize_analyses(diagnose_run(run(PW, failed("ReferenceError: x"))))
        for r in data[0]["results"]:
            del r["verdict"], r["verdict_confidence"]
        self.assertEqual(conclude(read_analyses(data)[0]).verdict, V.UNKNOWN)

    def test_two_settled_verdicts_that_disagree_are_unknown(self):
        a = self.one(PW, failed("ReferenceError: x"))
        import dataclasses
        a = dataclasses.replace(a, results=(
            AnalysisResult(category=C.NETWORK, verdict=V.ENVIRONMENT, verdict_confidence=.9),
            AnalysisResult(category=C.TEST_CODE, verdict=V.TEST_PROBLEM, verdict_confidence=.9)))
        self.assertEqual((conclude(a).verdict, conclude(a).settled), (V.UNKNOWN, False))

    def test_verdict_confidence_is_validated(self):
        with self.assertRaises(ValueError):
            AnalysisResult(verdict_confidence=2)


class Wiring(Quiet):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_env_secrets_are_found(self):
        with open(os.path.join(self.dir, ".env"), "w", encoding="utf-8") as f:
            f.write("APP_USER=me\nAPP_PASS=\"p@ss w0rd\"\n#SMTP_PASS=commented\nQA_AI_API_KEY=k-123\nBROWSER=chrome\n"
                    "OTP_SECRET=\nSMTP_PASS=abc\n")
        with mock.patch.dict(os.environ, {"APP_PASS": "from-env"}, clear=True):
            self.assertEqual(set(R.project_secrets(self.dir)), {"p@ss w0rd", "k-123", "from-env"})
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(R.project_secrets(os.path.join(self.dir, "nope")), ())

    def test_run_project_tests_says_why_each_test_failed(self):
        import json
        with open(os.path.join(self.dir, ".env"), "w", encoding="utf-8") as f:
            f.write("APP_PASS=hunter22\n")
        os.makedirs(os.path.join(self.dir, "node_modules"))
        path = os.path.join(self.dir, *R.RESULT_FILES["playwright"].split("/"))
        os.makedirs(os.path.dirname(path))
        data = dict(run(PW, failed("ReferenceError: hunter22 is not defined")), schema_version=1)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        said = []
        with mock.patch.object(E, "_test_command", return_value=[sys.executable, "-c", "raise SystemExit(1)"]):
            res = E.run_project_tests(self.dir, "playwright", cb=lambda m, *a: said.append(m))
        self.assertEqual(conclude(res["failures"][0]).verdict, V.TEST_PROBLEM)
        self.assertNotIn("hunter22", json.dumps(res["results"]) + str(res["failures"]))
        self.assertTrue([m for m in said if "Pays" in m and "problem in the test" in m], said)


if __name__ == "__main__":
    unittest.main()
