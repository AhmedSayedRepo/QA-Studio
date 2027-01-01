"""Regression Plan picks its people from the same drop-down as the Sprint Plan."""
import inspect
import types
import unittest
from unittest import mock

import flet as ft

import regression as R
import strings
import theme as T

MEMBERS = [{"name": "Dana Example", "email": "dana@example.com"},
           {"name": "Karim Sample", "email": "karim@example.com"}]


def walk(c):
    yield c
    for attr in ("content", "controls"):
        v = getattr(c, attr, None)
        for child in v if isinstance(v, list) else [v]:
            if isinstance(child, ft.Control):
                yield from walk(child)


class Picker(unittest.TestCase):
    def build(self, names=(), invalid=False, **kw):
        self.app = types.SimpleNamespace(
            project="Demo", page=mock.MagicMock(), creds={}, _members_cache=MEMBERS,
            _members_cache_project="Demo", _members_loading=False, _dd_closers=[], _dd_syncers={},
            _reg_res_names=list(names), _reg_res_open=True)
        self.changed = mock.Mock()
        self.root = R.resource_name_picker(
            self.app, "_reg_res_names", is_open_key="_reg_res_open", sync_key="reg_resources",
            invalid=invalid, on_change=self.changed, **kw)
        self.boxes = [c for c in walk(self.root) if isinstance(c, ft.Checkbox)]   # [all, Dana, Karim]
        self.field = next(c for c in walk(self.root) if isinstance(c, ft.Container)
                          and c.on_click and c.border and c.bgcolor == T.CARD)
        return self.root

    def tick(self, i, on=True):
        self.boxes[i].value = on
        self.boxes[i].on_change(types.SimpleNamespace(control=self.boxes[i]))

    def test_ticking_people_updates_the_plan_list(self):
        self.build()
        self.tick(1)
        self.tick(2)
        self.assertEqual(self.app._reg_res_names, ["Dana Example", "Karim Sample"])
        self.tick(1, False)
        self.assertEqual(self.app._reg_res_names, ["Karim Sample"])
        self.assertEqual(self.changed.call_count, 3)

    def test_a_typed_name_still_works(self):
        self.build(["Dana Example"], fill=True)
        tf = [c for c in walk(self.root) if isinstance(c, ft.TextField)][-1]
        tf.value = "Guest One, Guest Two, Dana Example"
        tf.on_submit(None)
        self.assertEqual(self.app._reg_res_names, ["Dana Example", "Guest One", "Guest Two"])
        self.assertTrue(self.boxes[1].value)

    def test_error_frame_stays_until_someone_is_chosen(self):
        self.build(["Dana Example"], invalid=True)      # e.g. count and names differ
        self.app._dd_closers[0]()
        self.assertEqual(self.field.border.top.color, T.RED)
        self.tick(2)
        self.assertEqual(self.field.border.top.color, T.BORDER)

    def test_count_line_follows_the_language(self):
        strings.set_ui_lang("ar")
        try:
            self.build()
            self.tick(1)
            want = strings.t("reg_resource_count", n=1)
            self.assertIn(want, [c.value for c in walk(self.root) if isinstance(c, ft.Text)])
        finally:
            strings.set_ui_lang("en")

    def test_both_screens_use_the_one_picker(self):
        self.assertIn('resource_name_picker(\n        app, "_cp_res_names"', inspect.getsource(R._create_screen))
        self.assertIn('resource_name_picker(\n        app, "_reg_res_names"', inspect.getsource(R.screen))


if __name__ == "__main__":
    unittest.main()
