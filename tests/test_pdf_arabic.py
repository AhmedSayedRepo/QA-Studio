"""Arabic in the PDF exports: joined letters, right to left, also when a line wraps."""
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pdf_text  # noqa: E402


def logical(drawn):
    """What a person reads, from what reportlab was given to draw."""
    import unicodedata
    from bidi.algorithm import get_display
    return unicodedata.normalize("NFKC", get_display(drawn, base_dir="R"))


class Text(unittest.TestCase):
    def test_letters_are_joined_and_read_from_the_right(self):
        drawn = pdf_text.text("اختبار الدفع")
        self.assertFalse(re.search("[\u0621-\u064a]", drawn), "isolated letters left")
        self.assertEqual(drawn[-1], "\ufe8d")          # the first letter is drawn last, on the right
        self.assertEqual(logical(drawn), "اختبار الدفع")

    def test_english_inside_arabic_stays_readable(self):
        drawn = pdf_text.text("فتح SHOP-12 (جديد)")
        self.assertIn("SHOP-12", drawn)
        self.assertEqual(logical(drawn), "فتح SHOP-12 (جديد)")

    def test_other_text_is_untouched(self):
        for value, want in (("Login & pay", "Login & pay"), ("Ödeme", "Ödeme"), (None, ""), (5, "5")):
            self.assertEqual(pdf_text.text(value), want)

    def test_only_right_to_left_cells_move_right(self):
        rows = [[pdf_text.text("دفع"), pdf_text.text("Pay دفع"), "Pay"]]
        self.assertEqual(pdf_text.rtl_cells(rows), [("ALIGN", (0, 0), (0, 0), "RIGHT")])

    def test_without_the_packages_the_export_still_works(self):
        with mock.patch.object(pdf_text, "_RESHAPER", None), mock.patch.object(pdf_text, "_load", side_effect=ImportError), \
                mock.patch.object(pdf_text.subprocess, "run", side_effect=OSError) as run:
            self.assertEqual(pdf_text.text("دفع"), "دفع")
            pdf_text.text("دفع")
            run.assert_called_once()                     # offline: not tried for every cell

    def test_the_packages_are_pinned_like_the_rest(self):
        with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as f:
            pinned = f.read().split()
        for package in pdf_text.PACKAGES:
            self.assertIn(package, pinned)


class Wrapping(unittest.TestCase):
    def lines(self, text, width, name="Normal"):
        from reportlab.lib.styles import getSampleStyleSheet
        style = getSampleStyleSheet()[name]
        style.fontName = pdf_text.pdf_font()
        made = pdf_text.paragraph(text, style, width)
        made.wrap(width, 1000)
        return made, [" ".join(w if isinstance(w, str) else w.text for w in getattr(line, "words", line[1] if isinstance(line, tuple) else []))
                      for line in made.blPara.lines]

    def test_the_first_words_are_on_the_first_line(self):
        text = "خطة اختبار الدفع بالبطاقة وفتح الطلبات بعد تسجيل الدخول ومراجعة الفاتورة"
        made, lines = self.lines(text, 150)
        self.assertGreater(len(lines), 1)
        self.assertEqual(" ".join(" ".join(logical(line) for line in lines).split()), text)
        self.assertEqual(made.style.alignment, 2)

    def test_a_title_stays_centered(self):
        self.assertEqual(self.lines("خطة الاختبار", 400, "Title")[0].style.alignment, 1)

    def test_signs_in_a_name_are_text_not_markup(self):
        for text in ("دفع & <b>شحن</b>", "Pay & <b>ship</b>"):
            self.assertIn("&", " ".join(self.lines(text, 400)[1]))


if __name__ == "__main__":
    unittest.main()
