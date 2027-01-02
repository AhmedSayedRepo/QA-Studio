"""The Automation activity panel: Arabic titles read from the right in every app
language, and a case's sign-in lines sit under it."""
import inspect
import unittest

import flet as ft

import engine as E
import log_view
import main
import strings
from test_failures_ui import walk


class ArabicLines(unittest.TestCase):
    def setUp(self):
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)
        strings.set_ui_lang("en")

    def line(self, msg, tone="dim"):
        box = main.QAStudio._auto_log_line(object.__new__(main.QAStudio), msg, tone)
        return box, [c for c in walk(box) if isinstance(c, ft.Text) and c.expand][0]

    def test_a_case_title(self):
        for title, arabic in (("فتح الطلبات", True), ("Open the orders", False)):
            header = main.QAStudio._auto_log_case_header(object.__new__(main.QAStudio), title)
            text = [c for c in walk(header) if isinstance(c, ft.Text) and c.value == title][0]
            self.assertEqual((text.rtl, text.text_align == ft.TextAlign.RIGHT), (arabic, arabic))

    def test_an_arabic_line_is_mirrored_with_its_icon(self):
        box, text = self.line("    فتح الطلبات")
        self.assertTrue(box.content.rtl and text.rtl)
        self.assertEqual((box.padding.left, box.padding.right > 0), (0, True))
        box, text = self.line("    Skipped: فتح الطلبات")
        self.assertFalse(box.content.rtl or text.rtl)
        self.assertEqual((box.padding.left > 0, box.padding.right), (True, 0))

    def test_a_story_line_has_one_marker(self):
        _, text = self.line("▸ orders.csv", "story")
        self.assertEqual(text.value, "orders.csv")

    def test_a_key_in_front_does_not_decide(self):
        for text, want in (("DEMO-12 · فتح الطلبات", True), ("[345] فتح", True), ("▸ Story DEMO-1 — فتح", True), ("DEMO-12 · Orders", False),
                           ("Login صفحة", False), ("", False), ("12", False)):
            self.assertEqual(log_view.is_arabic(text), want, text)


class SignInLines(unittest.TestCase):
    def test_a_fresh_sign_in_is_indented_like_the_rest_of_its_case(self):
        src = inspect.getsource(E.explore_and_map)
        body = src[src.index("def do_login("):src.index("have_creds = True")]
        self.assertIn('cb("    " + msg, tone)) if fresh else cb', body)
        self.assertEqual(body.count("cb("), 1, "a line of the sign-in that skips say()")


if __name__ == "__main__":
    unittest.main()
