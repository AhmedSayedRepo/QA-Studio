"""The green online dot on the profile picture is drawn whole."""
import types
import unittest
from unittest import mock

import flet as ft

import main
import theme as T

DOT = "#22C55E"


def _path(control, trail=()):
    """The controls above the dot, outermost first; None where there is no dot."""
    if getattr(control, "bgcolor", None) == DOT:
        return trail, control
    for name in ("content", "controls"):
        value = getattr(control, name, None)
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ft.Control):
                found = _path(child, trail + (control,))
                if found:
                    return found
    return None


class OnlineDot(unittest.TestCase):
    def chip(self, compact):
        app = types.SimpleNamespace(user={"name": "Ahmed", "role": "Admin"}, _identity_visuals={},
                                    _open_profile_picture_editor=None, _sign_out=None)
        with mock.patch.object(main.auth, "configured", return_value=True):
            return main.QAStudio._account_chip(app, compact=compact)

    def test_nothing_around_the_dot_cuts_it(self):
        for compact in (False, True):
            with self.subTest(compact=compact):
                above, dot = _path(self.chip(compact))
                stack = above[-1]
                self.assertIsInstance(stack, ft.Stack)
                self.assertGreaterEqual(min(dot.right, dot.bottom), 0)
                # The desktop pill is far wider than the dot; any other rounded
                # Container above the dot would cut its corner.
                rounded = [c for c in above if isinstance(c, ft.Container) and c.border_radius]
                self.assertEqual([c.border_radius for c in rounded], [] if compact else [999])

    def test_its_edge_is_solid_in_both_themes(self):
        before = T.MODE
        self.addCleanup(T.apply_theme, before)
        for mode in ("dark", "light"):
            T.apply_theme(mode)
            edge = _path(self.chip(False))[1].border.top.color
            self.assertEqual((edge, len(edge)), (T.MENU, 7))


if __name__ == "__main__":
    unittest.main()
