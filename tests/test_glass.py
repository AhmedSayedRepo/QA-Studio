"""glass.frost: a dialog's parts move into one frosted panel and stay reachable."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    import flet as ft
    import glass
    import theme as T
except Exception:  # pragma: no cover - flet is installed on dev PCs
    glass = None


@unittest.skipIf(glass is None or not hasattr(ft, "AlertDialog"), "flet not importable")
class Frost(unittest.TestCase):
    def setUp(self):
        self.addCleanup(T.apply_theme, T.MODE)

    def parts(self, dlg):
        return dlg.content.content.controls

    def test_title_body_and_actions_move_into_the_panel(self):
        body, ok, no = ft.Container(width=400), ft.TextButton("ok"), ft.TextButton("no")
        dlg = ft.AlertDialog(title=ft.Text("Title"), content=body, actions=[no, ok])
        glass.frost(dlg, side=20)
        title, middle, buttons = self.parts(dlg)
        self.assertEqual(title.content.value, "Title")
        self.assertIs(middle.content, body)
        self.assertEqual(buttons.content.controls, [no, ok])
        self.assertEqual(dlg.content.width, 440)
        self.assertIsNotNone(dlg.content.blur)
        self.assertEqual((dlg.title, dlg.actions), (None, []))

    def test_only_a_dialog_that_does_not_scroll_lets_its_body_flex(self):
        for scrollable in (False, True):
            dlg = ft.AlertDialog(content=ft.Text("x"), scrollable=scrollable)
            glass.frost(dlg)
            self.assertEqual(bool(self.parts(dlg)[0].expand), not scrollable)
            self.assertEqual(dlg.scrollable, scrollable)

    def test_new_content_keeps_the_title(self):
        dlg = ft.AlertDialog(title=ft.Text("Title"), content=ft.Text("one"))
        glass.frost(dlg)
        dlg.content = ft.Text("two")
        glass.frost(dlg)
        self.assertEqual(self.parts(dlg)[0].content.value, "Title")
        self.assertEqual(self.parts(dlg)[1].content.value, "two")

    def test_each_mode_has_its_own_picture(self):
        shown = []
        for mode in ("dark", "light"):
            T.apply_theme(mode)
            shown.append(glass.on_backdrop(ft.Text("x")).controls[0].src)
        self.assertNotEqual(shown[0], shown[1])


if __name__ == "__main__":
    unittest.main()
