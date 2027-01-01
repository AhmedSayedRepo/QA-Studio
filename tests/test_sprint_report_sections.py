"""Sprint Report: sections that open and close, on the screen and in Word; no orange."""
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    import flet as ft
except ImportError:
    ft = None
import strings  # noqa: E402


def report(lang="en"):
    def story(i, epic):
        return {"id": i, "title": "Story %d" % i, "t": "Story %d" % i, "epic": epic, "state": "Done"}
    bugs = [{"id": "B%d" % i, "title": "Bug", "state": s, "tags": "", "url": ""}
            for i, s in enumerate(["New", "Waiting", "Done"])]
    return {"sprint_name": "Sprint 7", "date": "01-01-2027", "lang": lang,
            "completed": [story(1, "Accounts"), story(2, "Payments")], "carried": [story(3, "")],
            "total_stories": 3, "bug_by_state": {"New": 1, "Waiting": 1, "Done": 1}, "total_bugs": 3,
            "regression_bugs": 0, "sprint_bugs": 3, "bugs": bugs}


def walk(c):
    yield c
    for k in ("content", "controls"):
        v = getattr(c, k, None)
        for ch in (v if isinstance(v, list) else [v]):
            if isinstance(ch, ft.Control):
                yield from walk(ch)


@unittest.skipIf(not hasattr(ft, "Control") or isinstance(ft, mock.Mock), "needs flet")
class Screen(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(ft.Container, "update", lambda s: None),
                  mock.patch.object(ft.Column, "update", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def draw(self, folded=()):
        import sprint_titles as S
        self.app = app = types.SimpleNamespace(
            readonly=False, connected=True, project="P", page=None, lang="en", creds={}, active="titles",
            ui_safe=lambda fn: fn(), shell=lambda t, s, body, badge: body, _st_folded=set(folded),
            _st_report=report(), _st_done=True, _st_msg=("warn", "w"), _st_iter_for="P")
        return list(walk(S.screen(app)))

    @staticmethod
    def bar(controls, text):
        """The title bar that holds this text."""
        return next(c for c in controls if isinstance(c, ft.Container) and c.on_click and c.ink
                    and isinstance(c.content, ft.Row)
                    and any(isinstance(x, ft.Text) and x.value == text for x in walk(c.content)))

    def body_of(self, controls, text):
        head = self.bar(controls, text)
        return head, next(c for c in controls if isinstance(c, ft.Column) and head in c.controls).controls[1]

    def test_each_title_opens_and_closes_its_own_section(self):
        controls = self.draw()
        for text in ("Completed", "In progress / carried over", "Bugs", "Accounts"):
            head, body = self.body_of(controls, text)
            self.assertTrue(body.visible, text)
            head.on_click(None)
            self.assertFalse(body.visible, text)
        self.assertTrue(self.body_of(controls, "Payments")[1].visible)
        self.bar(controls, "Completed").on_click(None)
        self.assertTrue(self.body_of(controls, "Completed")[1].visible)

    def test_a_redraw_keeps_a_closed_section_closed(self):
        self.assertFalse(self.body_of(self.draw({"bugs"}), "Bugs")[1].visible)

    def test_one_button_closes_and_opens_all(self):
        controls = self.draw()
        slot = next(c for c in controls if isinstance(c, ft.Container) and c.content is not None and any(
            getattr(x, "content", None) == strings.t("spr_collapse_all") for x in walk(c))
            and isinstance(c.content, ft.OutlinedButton))
        slot.content.on_click(None)
        self.assertFalse(self.body_of(controls, "Completed")[1].visible)
        self.assertEqual(slot.content.content, strings.t("spr_expand_all"))
        slot.content.on_click(None)
        self.assertEqual(self.app._st_folded, set())

    def test_no_orange_in_dark_or_light(self):
        import theme as T
        self.addCleanup(T.apply_theme, T.MODE)
        for mode in ("dark", "light"):
            T.apply_theme(mode)
            used = {str(getattr(c, k, None)) for c in self.draw() for k in ("color", "bgcolor")}
            for orange in (T.AMBER, T.AMBER_SOFT, "#F97316", "#EAB308"):
                self.assertFalse([u for u in used if orange in u], (mode, orange))

    def test_the_word_file_has_headings_word_can_close(self):
        import docx
        import sprint_titles as S
        import platform_caps
        import tempfile
        from docx.oxml.ns import qn
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(platform_caps, "export_base_dir", return_value=tmp):
            for lang in ("en", "ar"):
                doc = docx.Document(S._export_docx(types.SimpleNamespace(_st_report=report(lang))))
                levels = [p._p.pPr.find(qn("w:outlineLvl")).get(qn("w:val")) for p in doc.paragraphs
                          if p._p.pPr is not None and p._p.pPr.find(qn("w:outlineLvl")) is not None]
                self.assertEqual(levels, ["0", "1", "1", "0", "0"], lang)


class EveryLanguage(unittest.TestCase):
    def test_button_texts(self):
        for lang, table in strings._STRINGS.items():
            self.assertTrue(table.get("spr_collapse_all") and table.get("spr_expand_all"), lang)


if __name__ == "__main__":
    unittest.main()
