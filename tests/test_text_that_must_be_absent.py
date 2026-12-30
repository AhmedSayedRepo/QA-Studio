"""Found on Windows with a real BRD: a case titled "ظهور رسالة الحفظ بعد إضافة ملاحظة"
(the saved message appears after adding a note) was planned as a look-only check,
so its button was never pressed; and '"Note saved" is not visible' on a page that
was only opened blocked the whole project."""
import json
import shutil
import subprocess
import unittest

import engine as E

OPEN = {"action": "Open http://127.0.0.1:8099/", "expected": ""}


def case(title, *actions):
    return {"title": title, "steps": [OPEN] + [{"action": a, "expected": ""} for a in actions]}


class CaseType(unittest.TestCase):
    def test_a_title_about_something_appearing_does_not_hide_the_press(self):
        for title, action in (("ظهور رسالة الحفظ بعد إضافة ملاحظة", 'Click the "Add note" button'),
                              ("ظهور رسالة الحفظ بعد إضافة ملاحظة", 'اضغط على زر "Add note"'),
                              ("ظهور رسالة الحفظ", "الإجراء: النقر على زر الحفظ"),
                              ("Verify the message is displayed", 'User clicks "Save"'),
                              ("Verify the total is displayed", 'Go to the cart and select "2"'),
                              ("The label is displayed", 'Check the "I agree" checkbox')):
            self.assertEqual(E._classify_case(case(title, action)), "interaction", action)

    def test_a_look_only_case_stays_one(self):
        for title, *actions in (("التحقق من وجود زر المساعدة",), ("ظهور عنوان الصفحة", "التحقق من ظهور العنوان"),
                                ("Verify the existence of the logo", "Look at the header", 'Check that the "Click here" button is shown'),
                                ("The banner is displayed", "Go to the home page"), ("Help is visible", 'Verify the "Select all" checkbox is shown')):
            self.assertEqual(E._classify_case(case(title, *actions)), "presence", title)

    def test_a_visitor_is_not_a_failed_login(self):
        """The PDF's "for every visitor, without signing in" was planned as a login
        with bad credentials, and its test failed on the login page."""
        for title, *actions in (("وجود زر المساعدة لكل زائر بدون تسجيل دخول",), ("Help is displayed without signing in",),
                                ("وجود زر المساعدة", "Observe the page without logging in")):
            tc = case(title, *actions)
            self.assertEqual((E._classify_case(tc), E._infer_page_context(tc)), ("presence", "login"), title)     # "login": logged out
        self.assertEqual(E._classify_case(case("Orders open without a login", 'Click "Orders"')), "interaction")
        for title in ("Login without a password", "تسجيل الدخول بدون كلمة المرور", "Sign in with an empty field without signing in"):
            self.assertEqual(E._classify_case(case(title)), "negative_login", title)

    def test_other_types_are_as_before(self):
        self.assertEqual(E._classify_case(case("Add a note", 'Click "Add note"')), "interaction")
        self.assertEqual(E._classify_case(case("Login with a wrong password is displayed", "Enter the password")), "negative_login")


class Negative(unittest.TestCase):
    def it(self, expected, target="message", check="visible", n=1, **k):
        return dict({"role": "assertion", "target": target, "keywords": [], "kind": "text", "check": check, "expected": expected, "from_steps": [n]}, **k)

    def test_ways_to_say_it(self):
        for it in (self.it('"Note saved" is not visible'), self.it("", check="hidden"), self.it('"Note saved" is not shown'),
                   self.it("The message is not displayed"), self.it("The message disappears")):
            self.assertTrue(E._is_negative_assertion(it), it)
        for it in (self.it('"Note saved" is shown'), self.it('"Item not displayed" is shown'), self.it("")):
            self.assertFalse(E._is_negative_assertion(it), it)

    def test_two_opposite_facts_in_one_sentence(self):
        text = '"How can we help?" is shown and "Note saved" is not visible'
        self.assertFalse(E._is_negative_assertion(self.it(text, "How can we help? message")))
        gone = self.it(text, "Note saved message")
        self.assertTrue(E._is_negative_assertion(gone))
        steps = [{"action": 'Click the "Help" button', "expected": text}]
        self.assertEqual(E._absent_phrase(gone, steps), "Note saved")
        self.assertIsNone(E._absent_phrase(self.it(text, "status area", check="hidden"), steps))

    def test_the_text_comes_from_the_step(self):
        steps = [{"action": "Open x", "expected": '"Note saved" is not visible'}, {"action": 'Check that "Draft" is not visible', "expected": ""},
                 {"action": "Click it", "expected": "The spinner disappears"}]
        self.assertEqual(E._absent_phrase(self.it("not visible"), steps), "Note saved")
        self.assertEqual(E._absent_phrase(self.it("not visible", n=2), steps), "Draft")
        self.assertIsNone(E._absent_phrase(self.it("The spinner disappears", n=3), steps))
        self.assertIsNone(E._absent_phrase(self.it('"Note saved" is shown'), steps))

    def test_when_the_page_text_is_the_proof(self):
        msg = {"tag": "p", "id": "msg", "text": "Note saved"}
        self.assertTrue(E._absence_needs_page_text(None, "Note saved", False))
        self.assertTrue(E._absence_needs_page_text(msg, "Note saved", True), "it shows another text now")
        self.assertTrue(E._absence_needs_page_text({"tag": "button", "text": "Add note"}, "Note saved", True))
        self.assertFalse(E._absence_needs_page_text(msg, "Note saved", False), "it vanished: checked on the element, as before")
        self.assertFalse(E._absence_needs_page_text({"tag": "span", "cls": "shopping_cart_badge", "text": "1"}, "cart badge", True),
                         "the badge is still there: a real failure, not a missing text")


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class PageCheck(unittest.TestCase):
    def ask(self, value, text="", labels=(), shadow=""):
        page = """
const el = (a) => ({ getBoundingClientRect: () => ({ width: a.w === 0 ? 0 : 9, height: a.w === 0 ? 0 : 9 }), matches: () => true, type: a.type,
  value: a.value, getAttribute: (n) => a[n] || null, shadowRoot: a.shadow ? { children: [{ innerText: a.shadow }], querySelectorAll: () => [] } : null });
const doc = { body: { innerText: %s }, defaultView: { getComputedStyle: () => ({ visibility: 'visible', display: 'block' }) },
  querySelectorAll: () => %s.map(el) };
console.log((%s)('absent', %s, doc, { href: '' }));""" % (json.dumps(text), json.dumps(list(labels) + ([{"shadow": shadow}] if shadow else [])), E._PAGE_CHECK_FN, json.dumps(value))
        out = subprocess.run(["node", "-e", page], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip() == "true"

    def test_absent_and_present(self):
        self.assertTrue(self.ask("Note saved", "My notes Add note Help"))
        self.assertFalse(self.ask("Note saved", "My notes\nNOTE  saved"))
        self.assertFalse(self.ask("", "anything"), "nothing to look for proves nothing")

    def test_labels_values_and_components_count_as_shown(self):
        self.assertFalse(self.ask("Close", "", [{"aria-label": "Close"}]))
        self.assertTrue(self.ask("Close", "", [{"aria-label": "Close", "w": 0}]))
        self.assertFalse(self.ask("Draft", "", [{"value": "Draft 1", "type": "text"}]))
        self.assertTrue(self.ask("Draft", "", [{"value": "Draft 1", "type": "password"}]))
        self.assertFalse(self.ask("Note saved", "", shadow="Note saved"))

    def test_every_framework_gets_it(self):
        import automation_targets as A
        self.assertIn("absent", E._PAGE_CHECKS)
        self.assertIn("absent", A._E_PAGE_CHECKS)
        self.assertEqual(E._page_check_label("absent", "Note saved"), 'the page does not show "Note saved"')
        it = {"role": "assertion", "verb": "", "target": "x", "keywords": [], "kind": "text", "check": "absent", "value": "Note saved", "from_steps": [1]}
        java, js, cy = [], [], []
        E._emit_intent(java, "k", it)
        A._emit_pw_intent(js, "k", it, lambda i, **k: ("css", "p", True), {})
        A._emit_cy_intent(cy, "k", it, lambda i, **k: ("css", "p", True), {})
        for lines in (java, js, cy):
            self.assertIn('"absent", "Note saved"', "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
