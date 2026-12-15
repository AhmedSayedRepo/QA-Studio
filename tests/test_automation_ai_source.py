"""'AI from story' Automation source: AI cases in memory, CSV copy, no tracker writes."""
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import automation_ai_source as A  # noqa: E402
import backend_setup as B  # noqa: E402


class _FakeEngine:
    """Stands in for engine: records calls and the case style used."""

    def __init__(self, titles=("Login works", "Wrong password shows error"), fail=()):
        self.CASE_STYLE = "manual"
        self.titles = list(titles)
        self.fail = set(fail)
        self.calls = []
        self.styles_seen = []

    def set_case_style(self, style):
        self.CASE_STYLE = style
        return style

    def _is_arabic_out(self):
        return False

    def generate_titles(self, title, criteria, log=None, should_stop=None):
        self.calls.append(("titles", title))
        self.styles_seen.append(self.CASE_STYLE)
        return list(self.titles)

    def generate_steps(self, tc_title, criteria, log=None, should_stop=None):
        self.calls.append(("steps", tc_title))
        self.styles_seen.append(self.CASE_STYLE)
        if tc_title in self.fail:
            raise RuntimeError("provider down")
        return [{"precondition": "User is on the login page", "action": "Enter " + tc_title,
                 "expected": "Result for " + tc_title},
                {"precondition": "", "action": "", "expected": ""}]


def _story(sid, title="Login", ac="AC1 user can log in"):
    return types.SimpleNamespace(id=sid, fields={
        "System.Title": title, "Microsoft.VSTS.Common.AcceptanceCriteria": ac})


class StepShapeTests(unittest.TestCase):
    def test_precondition_folded_and_empty_dropped(self):
        out = A.to_automation_steps([
            {"precondition": "P", "action": "A", "expected": "E"},
            {"action": "", "expected": ""},
            {"action": "B", "expected": ""}])
        self.assertEqual(out, [
            {"index": 1, "action": "Precondition: P\nAction: A", "expected": "E"},
            {"index": 2, "action": "B", "expected": ""}])


class GenerateTests(unittest.TestCase):
    def test_writes_cases_with_automation_style_and_restores_it(self):
        eng = _FakeEngine()
        cases = A.generate_story_cases(eng, 42, "Login", "AC")
        self.assertEqual([c["id"] for c in cases], ["AI-42-1", "AI-42-2"])
        self.assertEqual(len(cases[0]["steps"]), 1)
        self.assertTrue(all(s == "automation" for s in eng.styles_seen))
        self.assertEqual(eng.CASE_STYLE, "manual")

    def test_failed_case_is_skipped_not_fatal(self):
        eng = _FakeEngine(fail={"Login works"})
        logs = []
        cases = A.generate_story_cases(eng, 7, "Login", "AC", log=lambda m, t="": logs.append(t))
        self.assertEqual([c["title"] for c in cases], ["Wrong password shows error"])
        self.assertEqual(cases[0]["id"], "AI-7-1")
        self.assertIn("warn", logs)


class CsvReuseTests(unittest.TestCase):
    def test_saved_csv_round_trips_and_is_reused(self):
        with tempfile.TemporaryDirectory() as d:
            eng = _FakeEngine()
            first = A.cases_for_stories(eng, d, [_story(1)])
            self.assertTrue(os.path.isfile(os.path.join(d, A.CSV_NAME)))
            n_calls = len(eng.calls)

            eng2 = _FakeEngine()
            again = A.cases_for_stories(eng2, d, [_story(1)])
            self.assertEqual(eng2.calls, [])          # no AI call on reuse
            self.assertEqual(again["1"], first["1"])  # same ids, titles, steps
            self.assertGreater(n_calls, 0)

    def test_new_story_added_without_dropping_saved_one(self):
        with tempfile.TemporaryDirectory() as d:
            A.cases_for_stories(_FakeEngine(), d, [_story(1)])
            A.cases_for_stories(_FakeEngine(titles=("Other",)), d, [_story(2, "Signup")])
            saved = A.load_saved(d)
            self.assertEqual(sorted(saved), ["1", "2"])
            self.assertEqual(saved["2"][0]["id"], "AI-2-1")

    def test_arabic_text_saved_for_excel(self):
        with tempfile.TemporaryDirectory() as d:
            A.cases_for_stories(_FakeEngine(titles=("تسجيل الدخول",)), d, [_story(3, "قصة")])
            with open(os.path.join(d, A.CSV_NAME), "rb") as fh:
                self.assertTrue(fh.read().startswith(b"\xef\xbb\xbf"))
            self.assertEqual(A.load_saved(d)["3"][0]["title"], "تسجيل الدخول")


class OpsTests(unittest.TestCase):
    def test_ops_serve_cases_per_story_and_write_nothing(self):
        cases = {"1": [{"id": "AI-1-1", "title": "T1", "steps": [{"index": 1, "action": "a", "expected": "e"}]}],
                 "2": [{"id": "AI-2-1", "title": "T2", "steps": []}]}
        ops = A.AiOps([_story(1), _story(2)], cases)
        suites = ops.discover_suites("P", "plan", ["1", "2"])
        self.assertEqual(ops.cases_for_suite("P", "plan", suites["1"]),
                         [{"workItem": {"id": "AI-1-1", "name": "T1"}}])
        self.assertEqual(ops.case_detail("AI-1-1")[1][0]["action"], "a")
        self.assertEqual(ops.case_data("AI-1-1"), [])
        self.assertEqual([s.id for s in ops.fetch_stories(["2"])], [2])
        for name in ("create_test_case", "write_steps", "create_case"):
            self.assertFalse(hasattr(ops, name))


class ModeTests(unittest.TestCase):
    def _app(self, mode, connected=True):
        return types.SimpleNamespace(connected=connected, project="P" if connected else None,
                                     auto_source_mode=mode, readonly=False)

    def test_ai_mode_needs_a_tracker(self):
        self.assertTrue(B.automation_uses_ai_source(self._app("ai")))
        self.assertFalse(B.automation_uses_ai_source(self._app("ai", connected=False)))
        self.assertFalse(B.automation_uses_ai_source(self._app("backend")))
        self.assertFalse(B.automation_uses_ai_source(self._app("file")))
        self.assertFalse(B.automation_uses_file_source(self._app("ai")))


if __name__ == "__main__":
    unittest.main()
