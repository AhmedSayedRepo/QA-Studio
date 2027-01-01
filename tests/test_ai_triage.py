"""The AI step for failures the rules could not settle: what is sent, what is
believed, and that it only runs when the user turned it on."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import automation_targets as A  # noqa: E402
import engine as E  # noqa: E402
import run_results as R  # noqa: E402
from failure_analysis import ai_triage as T  # noqa: E402
from failure_analysis.generated_tests import conclude, diagnose_run  # noqa: E402
from failure_analysis.models import Verdict as V  # noqa: E402
from tests.real_home import real_home  # noqa: E402

CHROME = shutil.which("google-chrome") or shutil.which("chrome")
DRIVER = shutil.which("chromedriver")
MISSING = ("TimeoutError: locator.click: Timeout 1200ms exceeded.\nCall log:\n"
           "  - waiting for getByRole('button', { name: 'Pay' })\n")


def test_row(error=MISSING, **kw):
    t = {"story": "Checkout", "browser": "Chrome", "file": "a.spec.js", "title": "Pays", "data_set": "",
         "status": "failed", "duration_ms": 9, "steps": ["Step 1 · Open", "Step 2 · Click Pay"], "failed_step": 1,
         "error_type": error.split(":")[0], "error": error, "stack": "at secretpath", "site_down": "",
         "screenshot": "test-results/a.png", "video": "", "page": ["heading: Shop", "button: Place order"]}
    t.update(kw)
    return t


test_row.__test__ = False


def found(*tests, secrets=()):
    return diagnose_run({"framework": "Playwright", "started_at": "", "setup_error": "", "tests": list(tests)}, secrets)


def answer(**kw):
    out = {"verdict": "test_problem", "confidence": "high", "evidence": "button: Place order",
           "reason": "Pay is now called Place order.", "advice": "Update the locator."}
    out.update(kw)
    return json.dumps(out)


class Quiet(unittest.TestCase):
    def setUp(self):
        sink = mock.patch("diag_log.log")
        sink.start()
        self.addCleanup(sink.stop)


class Triage(Quiet):
    def ask(self, *replies):
        self.prompts = []

        def run(prompt):
            self.prompts.append(prompt)
            r = replies[min(len(self.prompts), len(replies)) - 1]
            if isinstance(r, Exception):
                raise r
            return r
        return run

    def one(self, reply, test=None):
        return T.triage(found(test or test_row()), self.ask(reply))[0]

    def test_an_answer_gives_a_verdict_that_is_never_settled(self):
        end = conclude(self.one(answer()))
        self.assertEqual((end.verdict, end.settled, end.explanation, end.recommendation),
                         (V.TEST_PROBLEM, False, "Pay is now called Place order.", "Update the locator."))

    def test_settled_failures_are_not_sent(self):
        out = T.triage(found(test_row("ReferenceError: x is not defined")), self.ask(answer()))
        self.assertEqual((self.prompts, conclude(out[0]).verdict), ([], V.TEST_PROBLEM))

    def test_what_is_sent(self):
        T.triage(found(test_row(error=MISSING + "mail a.b@corp.com card 4111111111111111 pw hunter22"),
                       secrets=("hunter22",)), self.ask(answer()))
        p = self.prompts[0]
        for there in ("button: Place order", "Step 2 · Click Pay", "waiting for getByRole"):
            self.assertIn(there, p)
        for gone in ("a.b@corp.com", "4111111111111111", "hunter22", "secretpath", "a.png"):
            self.assertNotIn(gone, p)

    def test_the_ai_cannot_talk_a_likely_bug_away(self):
        # The page could have told it to. Both views are shown, and a person decides.
        t = test_row("Error: expected text: Pen\n\nexpect(received).toBeTruthy()", page=["title: Back soon"])
        a = self.one(answer(verdict="environment", evidence="title: Back soon", reason="It is in maintenance."), t)
        end = conclude(a)
        self.assertEqual(end.verdict, V.UNKNOWN)
        self.assertIn("did not show what the test expected", end.explanation)
        self.assertIn("It is in maintenance.", end.explanation)
        self.assertTrue(T.opinion(a))
        self.assertEqual(conclude(self.one(answer(verdict="app_bug", evidence="title: Back soon"), t)).verdict, V.APP_BUG)

    def test_typed_values_are_not_sent(self):
        steps = ['Step 1 · Open https://x.test/a?user=Mona', 'Step 2 · Type "Mona Ali" into "Name"',
                 'Step 3 · Type "Mo" in "Find" and pick "Mona "M" Ali"', 'Step 4 · Set "Budget" to "Mona"',
                 'Step 5 · Select "Mona" in "Customer"', 'Step 6 · Set cookie user=Mona', 'Step 7 · Click "Save"',
                 'Step 8 · Verify: The order is saved', 'Step 9 · Something new Mona']
        facts = T.facts_of(found(test_row(steps=steps, failed_step=1, title="Saves · Mona"))[0])
        self.assertNotIn("Mona", json.dumps(facts))
        self.assertEqual(facts["steps"][1:5], ['Step 2 · Type "[value]" into "Name"',
                                               'Step 3 · Type "[value]" in "Find" and pick "[value]"',
                                               'Step 4 · Set "Budget" to "[value]"', 'Step 5 · Select "[value]" in "Customer"'])
        self.assertEqual(facts["steps"][6:8], steps[6:8])
        self.assertEqual((facts["failed_step"], facts["test"]), (facts["steps"][1], "Saves"))

    def test_selenium_step_names_are_understood(self):
        facts = T.facts_of(found(test_row(steps=['Step 1 - Type "Mona" into "Name"', 'Step 2 - Click "Save"'], failed_step=1))[0])
        self.assertEqual(facts["steps"], ['Step 1 - Type "[value]" into "Name"', 'Step 2 - Click "Save"'])

    def test_page_content_quoted_by_an_error_is_not_sent(self):
        for error, kept in (
                ('Error: expect(locator).toHaveText(expected) failed\n\nLocator:  locator(\'td\')\nExpected: "Paid"\n'
                 'Received: "Mona owes 500"\nTimeout:  1200ms\n\nCall log:\n  - waiting for locator(\'td\')\n'
                 '    13 × locator resolved to <td title="Mona">Mona</td>\n       - unexpected value "Mona"\n',
                 ('Expected: "Paid"', "Received: [page text]", "waiting for locator")),
                ('Error: expect(locator).toHaveText(expected) failed\n\nReceived string: "a\nMona\n"\n', ("failed",)),
                ("TimeoutError: locator.click: Timeout 1ms exceeded.\nCall log:\n  - waiting for locator('#c')\n"
                 '      - <div data-n="Mona" class="cookie-bar">Mona</div> from <p>Mona</p> subtree intercepts pointer events\n',
                 ("intercepts pointer events", "cookie-bar")),
                ("AssertionError: Timed out retrying after 4000ms: expected '<td>' to have text 'Paid', but the text was "
                 "'Mona'", ("have text 'Paid'",)),
                ("AssertionError: expected 'Mona' to equal 'Paid'", ("to equal 'Paid'",)),
                ("element click intercepted: Element <a title=\"Mona\">Mona</a> is not clickable", ("is not clickable",)),
                ("unexpected alert open: {Alert text : Hello Mona}", ("unexpected alert open",))):
            with self.subTest(error[:70]):
                sent = T.facts_of(found(test_row(error))[0])["error"]
                self.assertNotIn("Mona", sent)
                for part in kept:
                    self.assertIn(part, sent)
        plain = "expected text: Total expected [true] but found [false]"
        self.assertEqual(T.facts_of(found(test_row(plain))[0])["error"], plain)

    def test_hostile_text_is_quick(self):
        import time
        began = time.monotonic()
        for text in ("<a " * 1300, "<a>" * 1300, "expected '" * 400, 'Type "' * 600, "a@" * 2000, "1 " * 2000,
                     "but was " * 500):
            T.facts_of(found(test_row(text, steps=["Step 1 · " + text], failed_step=0, page=[text]))[0])
        self.assertLess(time.monotonic() - began, 5)

    def test_answers_that_are_not_believed(self):
        for reply in (answer(evidence="button: Buy now"), answer(evidence=""), answer(evidence="a"),
                      answer(confidence="low"), answer(verdict="unknown"), answer(verdict="hacked"),
                      answer(reason=""), "not json", "[]", '{"verdict": ["x"]}', "", None):
            with self.subTest(reply):
                self.assertEqual(conclude(self.one(reply)).verdict, V.UNKNOWN)

    def test_the_same_failure_is_asked_once(self):
        out = T.triage(found(test_row(), test_row(title="Pays again")), self.ask(answer()))
        self.assertEqual((len(self.prompts), [conclude(a).verdict for a in out]), (1, [V.TEST_PROBLEM] * 2))

    def test_questions_are_capped(self):
        with mock.patch.object(T, "MAX_QUESTIONS", 2):
            T.triage(found(*[test_row(page=["button: %s" % c]) for c in "abcd"]), self.ask(answer()))
        self.assertEqual(len(self.prompts), 2)

    def test_a_provider_error_keeps_the_rules_and_stops_asking(self):
        tests = [test_row(page=["button: %s" % c]) for c in "abc"]
        said = []
        out = T.triage(found(*tests), self.ask(RuntimeError("no credit k-123")), on_error=said.append)
        self.assertEqual((len(out), len(self.prompts), len(said)), (3, 1, 1))
        self.assertEqual(conclude(out[0]).verdict, V.UNKNOWN)

    def test_the_answer_is_cleaned(self):
        a = T.triage(found(test_row()), self.ask(answer(reason="x" * 5000 + "\n\n")), secrets=())[0]
        self.assertLessEqual(len(conclude(a).explanation), 400)
        a = T.triage(found(test_row()), self.ask(answer(reason="use hunter22")), secrets=("hunter22",))[0]
        self.assertNotIn("hunter22", conclude(a).explanation)


class Page(Quiet):
    def test_reader_keeps_a_bounded_list_of_lines(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, *R.RESULT_FILES["playwright"].split("/"))
        os.makedirs(os.path.dirname(path))
        for page, want in ((["button: Pay", 5, "x hunter22"], ["button: Pay", "", "x [REDACTED]"]),
                           ("no", []), (None, []), (["b"] * 500, ["b"] * R.MAX_PAGE)):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"schema_version": 1, "tests": [test_row(page=page)]}, f)
            self.assertEqual(R.load(d, "playwright", secrets=("hunter22",))["tests"][0]["page"], want)

    def test_every_framework_records_it(self):
        self.assertIn("qa-page", A._PW_FIXTURES)
        self.assertIn("qaPageOutline", A._CY_SUPPORT_E2E)
        self.assertIn("page: x.page || []", A._report_mailer_js())
        java = E._sh_report_mailer("com.x")
        self.assertIn('m.put("page", t.page)', java)
        for text in (A._PW_FIXTURES, A._CY_SUPPORT_E2E, java):
            self.assertIn("__PAGE_OUTLINE_FN__" if text is not java else "function(doc)", text)

    @unittest.skipUnless(CHROME and DRIVER, "Chrome and chromedriver are not installed")
    def test_outline_in_a_real_browser(self):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        o = webdriver.ChromeOptions()
        o.binary_location = CHROME
        for a in ("--headless=new", "--no-sandbox"):
            o.add_argument(a)
        with real_home():
            d = webdriver.Chrome(options=o, service=Service(DRIVER))
        self.addCleanup(d.quit)
        d.get("about:blank")
        d.execute_script("document.title='Shop';document.body.innerHTML=arguments[0]", """
<h1>Orders of a.b@corp.com</h1><h2 style="display:none">Hidden</h2><button>Add</button><button>Add</button>
<button disabled>Pay 12345678</button><input type="submit" value="Send"><input value="Typed name"><textarea>Typed note</textarea>
<table><tr><th>Customer</th><td><h3>Mona Ali</h3><button>Edit Mona</button></td></tr></table>
<div role="grid"><button>Row 7</button></div><p>Ahmed owes 500</p><a href="#">Mona profile</a>
<div role="alert">Card refused</div><div role="status"><table><tr><td>Mona</td></tr></table></div>
<div class="alert"><ul><li>Mona</li></ul></div><h4>Key hunter123456 x!p@ss.word</h4><button>%s</button><div role="dialog" aria-label="Terms"><p>Secret body</p></div>
<iframe title="Payment"></iframe>""" % ("long " * 40))
        self.assertEqual(d.execute_script("return (" + E._PAGE_OUTLINE_FN + ")(document)"), [
            "title: Shop", "heading: Orders of [email]", "heading: Key [number] [email]", "button: Add (2)", "button: Pay [number] (disabled)",
            "button: Send", "button: (long text)", "message: Card refused", "dialog: Terms", "frame: Payment"])


class Wiring(Quiet):
    def go(self, **kw):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "node_modules"))
        path = os.path.join(d, *R.RESULT_FILES["playwright"].split("/"))
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"schema_version": 1, "framework": "Playwright", "tests": [test_row()]}, f)
        self.said = []
        with mock.patch.object(E, "_test_command", return_value=[sys.executable, "-c", "raise SystemExit(1)"]), \
                mock.patch.object(E, "ai_complete", return_value=answer()) as ai:
            res = E.run_project_tests(d, "playwright", cb=lambda m, *a: self.said.append(m), **kw)
        return res, ai

    def test_off_unless_asked_for(self):
        _, ai = self.go()
        ai.assert_not_called()

    def test_the_report_opens_by_itself_unless_a_chat_started_the_run(self):
        show = "import os; print('✓ open=' + os.environ.get('OPEN_REPORT', 'as the project says'))"
        for more, said in (({}, "as the project says"), ({"open_report": False}, "false")):
            lines = []
            with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"PYTHONIOENCODING": "utf-8"}), \
                    mock.patch.object(E, "_test_command", return_value=[sys.executable, "-c", show]):
                os.environ.pop("OPEN_REPORT", None)
                os.makedirs(os.path.join(d, "node_modules"))
                E.run_project_tests(d, "playwright", cb=lambda m, *a: lines.append(m), **more)
            self.assertTrue(any("open=" + said in x for x in lines), lines)

    def test_on(self):
        res, ai = self.go(ai_triage=True)
        self.assertEqual(ai.call_args.kwargs["usage_tag"], "failure_triage")
        self.assertIn("failure_triage", E._USAGE_TAG_LABELS)
        self.assertFalse(ai.call_args.kwargs.get("images"))
        self.assertEqual(conclude(res["failures"][0]).verdict, V.TEST_PROBLEM)
        self.assertTrue([m for m in self.said if "AI" in m and "Place order" in m], self.said)

    def test_run_and_push_passes_the_choice_on(self):
        with mock.patch.object(E, "run_project_tests", return_value={}) as run:
            E.run_and_push("x", "playwright", {}, ai_triage=True)
        self.assertTrue(run.call_args.kwargs["ai_triage"])

    def test_switch_text_in_every_language(self):
        import strings
        prev = strings.UI_LANG
        self.addCleanup(setattr, strings, "UI_LANG", prev)
        seen = set()
        for lang in ("en", "ar", "fr", "tr", "es", "de", "nl"):
            strings.UI_LANG = lang
            seen.add(strings.t("auto_ai_triage"))
        self.assertEqual(len(seen), 7)


if __name__ == "__main__":
    unittest.main()
