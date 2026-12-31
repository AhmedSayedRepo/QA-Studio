"""Arabic titles and rules run from the right, also between English text."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import flet as ft

import engine as E
from failures_ui import _text
from tests.test_report_verdicts import NODE, JavaScriptReport as _Report

RIGHT = ("ظهور رسالة الحفظ بعد الضغط على Add note", '"Help" يظهر لكل زائر', "1. افتح الصفحة", "«Help» زر", "شهادة")
LEFT = ('Click the "حفظ" button', "Open http://x/", '"حفظ" is shown', "BRD.pdf", "", "12 / 3", "Certificate | شهادة")
RTL = '<span dir="rtl" style="display:block;direction:rtl;text-align:right">%s</span>'


class Texts(unittest.TestCase):
    def test_the_words_around_a_quoted_name_decide(self):
        self.assertEqual([t for t in RIGHT if not E._starts_rtl(t)], [])
        self.assertEqual([t for t in LEFT if E._starts_rtl(t)], [])

    def test_a_dialog_text(self):
        for value, rtl, align in ((RIGHT[0], True, ft.TextAlign.RIGHT), (LEFT[0], False, ft.TextAlign.START)):
            text = _text(value, 13, expand=True)
            self.assertEqual((text.rtl, text.text_align, text.expand), (rtl, align, True))
        self.assertEqual(_text('رسالة "Why?"').value, 'رسالة \u2068"Why?"\u2069')
        self.assertEqual(_text("• BRD.pdf: يجب", rtl=True).text_align, ft.TextAlign.RIGHT)


@unittest.skipUnless(NODE, "node is not installed")
class Report(_Report):
    def test_every_report(self):
        run = ("const run = { framework: 'Playwright', duration: 9, env: {}, stories: [{ name: %s, file: 'a', tests: [{ title: %s, status: 'failed', failIdx: 0,"
               " steps: ['Step 1 · افتح الصفحة'], error: 'Boom' }, { title: 'English title', status: 'passed' }] }] };" % (json.dumps("متطلبات.pdf"), json.dumps(RIGHT[0])))
        for page in ("m.buildHtml(run, 'file', 'd.html')", "m.buildHtml(run, 'email')", "require('fs').readFileSync(m.writeDetailed(run, 'out', ''), 'utf8')"):
            html = self.node(run + "console.log(%s)" % page)
            for text in ("متطلبات.pdf", RIGHT[0]):
                self.assertIn(RTL % text, html, page)
            self.assertNotIn(RTL % "English title", html, page)
        self.assertIn(RTL % "افتح الصفحة", html)

    def test_the_same_choice_as_the_app(self):
        self.assertIn('<bdi>&quot;Why?&quot;</bdi>', self.node("console.log(m.txt(%s))" % json.dumps('رسالة "Why?"')))
        got = json.loads(self.node("console.log(JSON.stringify(%s.map((t) => m.txt(t).startsWith('<span'))))" % json.dumps(RIGHT + LEFT)))
        self.assertEqual(got, [True] * len(RIGHT) + [False] * len(LEFT))


for _name in [n for n in dir(_Report) if n.startswith("test_")]:
    setattr(Report, _name, None)


class Java(unittest.TestCase):
    @unittest.skipUnless(shutil.which("javac"), "javac not installed")
    def test_the_same_choice_in_selenium(self):
        src = E._sh_report_mailer("p")
        parts = [src[src.index("    private static String %s(String v) {" % n):] for n in ("esc", "txt")]
        body = "".join(p[:p.index("\n    }\n") + 7] for p in parts)
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "T.java"), "w", encoding="utf-8") as f:
                f.write("public class T {\n%s public static void main(String[] a) { for (String s : new String[]{%s}) System.out.print(txt(s).startsWith(\"<span\") ? 1 : 0); } }"
                        % (body, ", ".join(json.dumps(t) for t in RIGHT + LEFT)))
            subprocess.run(["javac", "-encoding", "UTF-8", "-d", d, os.path.join(d, "T.java")], check=True, capture_output=True)
            out = subprocess.run(["java", "-cp", d, "T"], check=True, capture_output=True, text=True).stdout
        self.assertEqual(out, "1" * len(RIGHT) + "0" * len(LEFT))


if __name__ == "__main__":
    unittest.main()
