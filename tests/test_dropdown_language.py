"""The shared drop-down list and its "clear all" pill speak the app's language."""
import pathlib
import re
import types
import unittest
from unittest import mock

import flet as ft

import regression as R
import strings

ROOT = pathlib.Path(__file__).resolve().parents[1]
OPTIONS = [("a", "1"), ("b", "2")]
ENGLISH = ("selected", "clear all", "select all")


def texts(c):
    if isinstance(c, ft.Text):
        yield c.value
    for attr in ("content", "controls"):
        v = getattr(c, attr, None)
        for child in v if isinstance(v, list) else [v]:
            if isinstance(child, ft.Control):
                yield from texts(child)


def boxes(c):
    if isinstance(c, ft.Checkbox):
        yield c
    for attr in ("content", "controls"):
        v = getattr(c, attr, None)
        for child in v if isinstance(v, list) else [v]:
            if isinstance(child, ft.Control):
                yield from boxes(child)


class DropdownLanguage(unittest.TestCase):
    def setUp(self):
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)

    def dropdown(self, options=OPTIONS, selected=("a",)):
        return R._checkbox_multiselect(options, list(selected), lambda *a: None, lambda *a: None, is_open=True,
                                       on_open=lambda: None, placeholder="", empty="", page=mock.MagicMock())

    def no_english(self, control):
        for value in texts(control):
            for word in ENGLISH:
                self.assertNotIn(word, (value or "").lower(), strings.UI_LANG)

    def test_every_language_but_english(self):
        for lang in ("ar", "fr", "tr", "es", "de", "nl"):
            strings.set_ui_lang(lang)
            for control in (self.dropdown(), self.dropdown(selected=()), self.dropdown([], ()),
                            R._clear_chip(lambda e: None)):
                self.no_english(control)

    def test_the_count_stays_translated_after_a_tick(self):
        strings.set_ui_lang("ar")
        root = self.dropdown()
        box = list(boxes(root))[-1]
        box.value = True
        box.on_change(types.SimpleNamespace(control=box))
        self.no_english(root)
        self.assertEqual(list(texts(root)).count("تم تحديد 2"), 2)

    def test_english_is_unchanged(self):
        strings.set_ui_lang("en")
        self.assertIn("1 selected", list(texts(self.dropdown())))
        self.assertIn("Clear all", list(texts(R._clear_chip(lambda e: None))))

    def test_no_screen_writes_the_count_in_english_itself(self):
        found = [f"{name}:{n}" for name in ("regression.py", "modals.py", "main.py", "sprint_titles.py", "task_manager.py")
                 for n, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1)
                 if re.search(r'f"[^"]*\}[^"{]* selected"', line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
