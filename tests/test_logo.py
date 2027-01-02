"""The QA Studio logo in the app is large enough in its box and stands out in both modes."""
import os
import sys
import unittest

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import theme as T  # noqa: E402
import ui  # noqa: E402


def _light(rgb):
    part = [c / 255 / 12.92 if c <= 10 else ((c / 255 + .055) / 1.055) ** 2.4 for c in rgb]
    return .2126 * part[0] + .7152 * part[1] + .0722 * part[2]


def _contrast(a, b):
    a, b = sorted((_light(a), _light(b)))
    return (b + .05) / (a + .05)


class Logo(unittest.TestCase):
    def tearDown(self):
        T.apply_theme("light")

    def test_it_fills_its_box_and_stands_out(self):
        # The tile behind it in the Sprint Summary window, as Ahmed's screen showed it, and the light one.
        for dark, behind in ((True, (36, 86, 111)), (False, (214, 244, 251))):
            image = Image.open(ui._logo_path(dark)).convert("RGBA")
            left, top, right, bottom = image.getchannel("A").point(lambda a: 255 * (a > 60)).getbbox()
            self.assertGreater(max(right - left, bottom - top) / image.width, .9)
            solid = [p[:3] for p in image.getdata() if p[3] > 250]
            self.assertGreater(min(_contrast(p, behind) for p in solid), 3, "dark" if dark else "light")

    def test_it_follows_the_mode_unless_told(self):
        for mode in ("dark", "light"):
            T.apply_theme(mode)
            self.assertEqual(ui.logo_img(32).src, ui._logo_path(mode == "dark"))
            self.assertEqual(ui.logo_img(32, dark=True).src, ui._logo_path(True))

    def test_the_builds_take_it_along(self):
        for name in ("build.bat", os.path.join(".github", "workflows", "build-apk.yml")):
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                text = f.read()
            for names in ui._LOGO_FILES.values():
                self.assertIn(names[0], text, name)


if __name__ == "__main__":
    unittest.main()
