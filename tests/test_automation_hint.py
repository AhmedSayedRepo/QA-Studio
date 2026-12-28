"""Automation: the 'choose a file / pick a plan' note sits inside the
Test-case source card, not floating between cards with a light-theme border."""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SetupHintPlacement(unittest.TestCase):
    def test_hint_inside_source_card(self):
        with open(os.path.join(ROOT, "automation.py"), encoding="utf-8") as f:
            src = f.read()
        card_src = src[src.index("source_card = card(ft.Column(["):src.index("framework_card = card(")]
        self.assertIn("app._auto_hint_ctr,", card_src)
        # The steps are built from whole cards: the note is never placed on its own.
        panels = src[src.index("panels = {"):]
        self.assertNotIn("_auto_hint_ctr", panels[:400])
        self.assertNotIn("#EAD9A8", src)

    def test_hint_follows_the_selection_without_a_render(self):
        with open(os.path.join(ROOT, "automation.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("visible=not ready", src)
        refresh = src[src.index("def _auto_refresh_gen_btn"):src.index("app._auto_refresh_gen_btn =")]
        self.assertIn("hint.visible = not app._auto_buttons_ready", refresh)
        self.assertIn("hint.update()", refresh)


if __name__ == "__main__":
    unittest.main()
