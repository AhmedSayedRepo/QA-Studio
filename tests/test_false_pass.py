"""A test must not pass when the app is broken: a saved step never settles for
"whatever is in that place now", and a check for a text reads the text."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import automation_targets as A  # noqa: E402
import engine as E  # noqa: E402

NODE = shutil.which("node")
PLACE = "body > button:nth-of-type(1)"
BUTTON = {"by": "xpath", "value": '//button[normalize-space()="Add note"]', "verified": True,
          "fallbacks": [{"by": "css", "value": PLACE}, {"by": "css", "value": ".add"}]}
MESSAGE = {"by": "id", "value": "msg", "verified": True, "text": "Note saved",
           "fallbacks": [{"by": "css", "value": "#msg"}]}


def step(role="action", locator=None, **kw):
    it = {"role": role, "verb": "" if role == "assertion" else "click", "target": "Add note button",
          "keywords": ["Add note"], "kind": "button", "value": "", "check": "", "expected": "", "from_steps": [2],
          "inspection_source": "live", "live_locator": locator or BUTTON}
    it.update(kw)
    return it


def saved(locator=None, **kw):
    return step("assertion", locator or MESSAGE, target="Note saved message", keywords=["Note saved"],
                kind="text", check="text_visible", **kw)


def emit(kind, intent):
    lines = []
    if kind == "selenium":
        E._emit_intent(lines, "k", intent)
    else:
        fn = A._emit_pw_intent if kind == "playwright" else A._emit_cy_intent
        fn(lines, "k", intent, E._seed_locator_for_intent, {})
    return "\n".join(lines)


ALL = ("playwright", "cypress", "selenium")


class Fallbacks(unittest.TestCase):
    def test_a_place_on_the_page_is_never_a_fallback(self):
        for kind in ALL:
            with self.subTest(kind):
                code = emit(kind, step())
                self.assertNotIn("nth-of-type", code)
                self.assertIn(".add", code)

    def test_a_place_stays_when_it_is_all_there_is(self):
        # A list of identical checkboxes: the place is the step's own locator.
        for kind in ALL:
            self.assertIn("nth-of-type", emit(kind, step(locator={"by": "css", "value": PLACE, "verified": True})))

    def test_cypress_keeps_the_place_only_for_xpath_it_cannot_read(self):
        odd = dict(BUTTON, value="//button[normalize-space()=concat(\"a\", '\"', \"b\")]")
        self.assertIn("nth-of-type", emit("cypress", step(locator=odd)))
        self.assertNotIn("nth-of-type", emit("playwright", step(locator=odd)))


class ExpectedText(unittest.TestCase):
    def test_the_text_that_was_seen_is_kept(self):
        it = {"role": "assertion", "keywords": ["saved", "Note saved"], "target": "message", "expected": ""}
        self.assertEqual(E._seen_text(it, {"text": "  NOTE   saved at 10:00 "}), "Note saved")
        self.assertEqual(E._seen_text(dict(it, expected="Note saved at"), {"text": "Note saved at 10:00"}), "Note saved at")
        self.assertEqual(E._seen_text(it, {"text": "Something else"}), "")
        self.assertEqual(E._seen_text(dict(it, keywords=["تم الحفظ"]), {"text": "تمّ الحفظ بنجاح"}), "تم الحفظ")
        self.assertEqual(E._seen_text(it, None), "")

    def test_every_framework_checks_it(self):
        for kind in ALL:
            with self.subTest(kind):
                code = emit(kind, saved())
                self.assertRegex(code, r'ssertVisible\(.*"Note saved"\)')
                self.assertIn("expected text: Note saved" if kind != "cypress" else '"Note saved");', code)

    def test_a_plan_saved_before_this_gets_it_from_its_locators(self):
        old = {"by": "id", "value": "msg", "verified": True,
               "fallbacks": [{"by": "xpath", "value": '//p[normalize-space()="Note saved"]'}]}
        self.assertRegex(emit("playwright", saved(old)), r'"Note saved"\)')

    def test_without_a_known_text_the_check_is_as_before(self):
        plain = {"by": "id", "value": "logo", "verified": True}
        self.assertNotIn("expected text", emit("playwright", step("assertion", plain, target="Logo", keywords=["Logo"])))
        self.assertIn('Assert.assertTrue(heal.assertVisible("k", Healer.toBy("id", "logo"), "',
                      emit("selenium", step("assertion", plain, target="Logo", keywords=["Logo"])))

    def test_the_generated_selenium_helper_has_the_check(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        E.build_selfhealing_project(d, [], "http://x", login=None, cb=lambda *a, **k: None)
        path = next(os.path.join(p, "Healer.java") for p, _, f in os.walk(d) if "Healer.java" in f)
        with open(path, encoding="utf-8") as f:
            self.assertIn("boolean assertVisible(String key, By seed, String intentJson, String text)", f.read())


class Replay(unittest.TestCase):
    def go(self, body, *intents, dom):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import test_replay_verify as F
        drv = F.Drv(body=body)
        for (by, value), key in dom.items():
            drv.put(by, value, drv.el(key))
        packs = F._seq(("t", 3, list(intents)))
        return E.replay_sequenced(packs, "https://app.test/", {}, lambda: drv, F.By, wait=0, sleep=lambda s: None)

    def test_a_wrong_text_fails(self):
        dom = {("id", "msg"): "msg"}
        self.assertEqual(self.go("Note saved", saved(), dom=dom)["failed"], 0)
        r = self.go("How can we help?", saved(), dom=dom)
        self.assertEqual((r["failed"], r["cases"][0]["reason"]), (1, "wrong-text"))

    def test_the_place_is_not_clicked_instead(self):
        r = self.go("", step(), dom={("css selector", PLACE): "help"})
        self.assertEqual(r["failed"], 1)


@unittest.skipUnless(NODE, "node is not installed")
class CypressSelectors(unittest.TestCase):
    def test_our_own_xpaths_are_read_by_their_text(self):
        js = A._CY_HEALER_JS
        fn = js[js.index("function toSelector"):js.index("// Poll for a locator")]
        cases = [E._to_locator({"tag": "button", "text": "Add note"})["value"], '//*[@aria-label="Close it"]',
                 '//input[@value="Send"]', "//a[normalize-space()='say \"hi\"']",
                 '(//a[contains(normalize-space(), "report.txt")])[last()]',
                 '(//a[contains(normalize-space(), "report.txt")])[1]', "/html/body/div[2]", "//div[3]/a"]
        r = subprocess.run([NODE, "-e", fn + "\nconsole.log(JSON.stringify(%s.map((v)=>toSelector({by:'xpath',value:v}))))"
                            % json.dumps(cases)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [
            'button:qaText("Add note")', '*[aria-label="Close it"]', 'input[value="Send"]', 'a:qaText("say \\"hi\\"")',
            'a:contains("report.txt"):last', 'a:contains("report.txt"):first', None, None])


if __name__ == "__main__":
    unittest.main()
