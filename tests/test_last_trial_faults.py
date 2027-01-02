"""The last faults of the PC trial: an empty test account says so, "after
sign-in" cases run signed in, and a Stop is never an AI failure."""
import re
import types
import unittest
from unittest import mock

import flet as ft

import auto_wizard
import automation
import automation_targets as A
import engine as E
import step_review_ui
import strings
from test_failures_ui import walk


class EmptyAccount(unittest.TestCase):
    """The three projects stop a sign-in without an account at once, in words
    that the failure analysis settles as a setting to fill in."""

    def test_every_sign_in_checks_the_account_first(self):
        for name, code, start, first_step, needs in (
                ("Playwright", A._PW_AUTH_JS, "async function performLogin(page) {", "await openLoginPage(page)", ["needAccount()"]),
                ("Cypress", A._CY_HEALER_JS, "Cypress.Commands.add('performLogin'", "cy.openLoginPage()", ["needAccount()"]),
                ("Selenium", E._sh_base_test("p"), "protected void performLogin() {", "heal.act(",
                 ['need("APP_USER")', 'need("APP_PASS")'])):
            with self.subTest(name):
                body = code[code.index(start):]
                before = body[:body.index(first_step)]
                for need in needs:
                    self.assertIn(need, before)

    def test_the_message_is_settled_as_a_missing_setting(self):
        from failure_analysis.environment import CredentialsAnalyzer
        java = E._sh_config("p", "", "")
        said = [A._CRED_MISSING % "APP_USER", "APP_USER " + java[java.index("is not set: add"):][:60]]
        self.assertIn(".env", said[1])
        rule = CredentialsAnalyzer.rules[0].first_line
        for text in said:
            self.assertTrue(rule.search("Error: " + text), text)

    def test_cypress_says_it_before_it_saves_a_session(self):
        body = A._CY_HEALER_JS[A._CY_HEALER_JS.index("Cypress.Commands.add('loginSession'"):]
        self.assertIn("needAccount()", body[:body.index("cy.session(")])


class AfterSignIn(unittest.TestCase):
    def test_open_orders_after_sign_in_runs_signed_in(self):
        for title in ("فتح الطلبات بعد تسجيل الدخول", "فتح الطلبات بعد الدخول", "عرض الطلبات بعد نجاح تسجيل الدخول",
                      "Open orders after login", "Open orders after the user logs in", "Open orders after a successful sign-in",
                      "Orders after being logged in"):
            self.assertEqual(E._infer_page_context({"title": title}), "app", title)

    def test_the_generated_test_runs_signed_in_too(self):
        tc = {"title": "فتح الطلبات بعد تسجيل الدخول", "steps": [{"action": 'Click "Orders"', "expected": '"Your orders" is shown'}]}
        suite = E.validate_and_sequence_suite([{"story": {"id": "S", "title": "Orders"}, "test_cases": [tc]}], want_ai=False)
        self.assertEqual([c["bucket"] for s in suite for c in s["cases"] if c["title"] == tc["title"]], [3])

    def test_the_sign_in_page_itself_still_runs_signed_out(self):
        for title in ("عناصر صفحة تسجيل الدخول", "زر اللغة قبل تسجيل الدخول", "تسجيل الدخول بحساب صحيح",
                      "Login page shows the logo", "The message after the login page loads on the sign in page",
                      "بعد تسجيل الدخول الخاطئ تبقى صفحة تسجيل الدخول"):
            self.assertEqual(E._infer_page_context({"title": title}), "login", title)


class StopWhileWaiting(unittest.TestCase):
    TC = {"title": "t", "steps": [{"action": "Click Save", "expected": "Saved"}]}

    def test_a_stop_is_not_a_failed_answer(self):
        said = []
        with mock.patch.object(E, "ai_complete", side_effect=E.StopRequested()):
            with self.assertRaises(E.StopRequested):
                E.compile_test_case(self.TC, log=lambda m, *a: said.append(m))
        self.assertFalse([m for m in said if "failed" in m], said)

    def test_a_message_names_claude_when_claude_was_asked(self):
        with mock.patch.object(E, "AI_ROUTE", types.SimpleNamespace(on=lambda: True)):
            self.assertTrue(E.friendly_ai_error(RuntimeError("no answer")).startswith("Claude: "))
            self.assertIn("Claude failed", E._paused_on_error_msg())
        with mock.patch.object(E, "AI_ROUTE", None), mock.patch.object(E, "AI_PROVIDER", "openai"):
            self.assertTrue(E.friendly_ai_error(RuntimeError("no answer")).startswith("OpenAI: "))


class Screens(unittest.TestCase):
    def test_the_arrow_of_a_section_turns(self):
        app = types.SimpleNamespace()
        section = auto_wizard.fold(app, "x", "mc_title", ft.Icons.MAIL, False, ft.Text("body"))
        arrow = [c for c in walk(section) if isinstance(c, ft.Icon)][-1]
        head = section.controls[0]
        self.assertEqual(arrow.icon, ft.Icons.KEYBOARD_ARROW_DOWN)
        head.on_click(None)
        self.assertEqual(arrow.icon, ft.Icons.KEYBOARD_ARROW_UP)
        head.on_click(None)
        self.assertEqual(arrow.icon, ft.Icons.KEYBOARD_ARROW_DOWN)

    def test_no_screen_changes_an_icon_by_its_old_name(self):
        import glob
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for path in glob.glob(os.path.join(root, "*.py")):
            with open(path, encoding="utf-8") as f:
                self.assertFalse(re.findall(r"\.name = \(?ft\.Icons", f.read()), path)

    def test_the_header_counts_a_story_picked_in_place(self):
        app = types.SimpleNamespace(_header_sub=ft.Text("x"), _auto_selected=[{"id": 1}])
        with mock.patch.object(automation.backend_setup, "automation_uses_file_source", lambda app: False):
            automation._follow_stories(app)
            self.assertEqual(app._header_sub.value, strings.t("auto_stories_selected", n=1))
            app._auto_selected = []
            automation._follow_stories(app)
            self.assertEqual(app._header_sub.value, strings.t("auto_no_stories"))

    def test_the_review_buttons_wrap_inside_the_window(self):
        built = []
        report = {"ready": 3, "total": 7, "empty": [], "items": []}
        with mock.patch.object(step_review_ui, "_wait", lambda app, build, d: built.append(build(lambda a: None))):
            step_review_ui.ask_review(types.SimpleNamespace(), report, __file__)
        dlg, = built
        row, = dlg.actions
        self.assertTrue(row.wrap)
        self.assertEqual((row.width, len(row.controls)), (dlg.content.width, 5))


if __name__ == "__main__":
    unittest.main()
