"""A checkbox and the words next to it are on one line, on every screen."""
import ast
import glob
import os
import unittest
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _is(node, name):
    return isinstance(node, ast.Call) and getattr(node.func, "attr", "") == name


def rows():
    """(where, alignment) of every ft.Row that has a checkbox as one of its items."""
    for path in glob.glob(os.path.join(ROOT, "*.py")):
        with open(path, encoding="utf-8") as f, warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(f.read())
        names = {t.id for a in ast.walk(tree) if isinstance(a, ast.Assign) and _is(a.value, "Checkbox")
                 for t in a.targets if isinstance(t, ast.Name)}
        for row in ast.walk(tree):
            if _is(row, "Row") and row.args and isinstance(row.args[0], ast.List) and any(
                    _is(item, "Checkbox") or isinstance(item, ast.Name) and item.id in names for item in row.args[0].elts):
                how = [getattr(k.value, "attr", "?") for k in row.keywords if k.arg == "vertical_alignment"]
                yield "%s:%d" % (os.path.basename(path), row.lineno), how[0] if how else "CENTER"     # Flet's default


class CheckboxRows(unittest.TestCase):
    def test_the_words_are_level_with_the_box(self):
        found = list(rows())
        self.assertGreater(len(found), 10)
        self.assertEqual([where for where, how in found if how != "CENTER"], [])


if __name__ == "__main__":
    unittest.main()
