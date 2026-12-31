"""A step's own expected result reaches the script. In a trial the step "Open the
page", with '"Add note" button is visible', was in the file and not in the test:
the AI that turns steps into a plan keeps one or two checks for a whole case."""
import json
import unittest
from unittest import mock

import engine as E

FILE, STORY = {"id": "file-73d6f41adac5", "title": "BRD.pdf"}, {"id": "12", "title": "Notes"}
OPEN, HELP = "Open http://x/", 'Click the "Help" button'


def intent(role, n, name, check="", **k):
    return dict({"role": role, "verb": "", "target": name, "keywords": [name], "kind": "text", "value": "", "check": check, "expected": "",
                 "from_steps": n if isinstance(n, list) else [n]}, **k)


PLAN = [intent("action", 1, "page", verb="navigate", kind="link"), intent("action", 2, "Help", verb="click", kind="button"),
        intent("assertion", 2, "How can we help?", "visible")]


class Results(unittest.TestCase):
    def compile(self, *steps, plan=PLAN, story=FILE):
        tc = {"title": "Help answers", "steps": [{"action": a, "expected": e} for a, e in steps]}
        with mock.patch.object(E, "ai_complete", return_value=json.dumps({"page": "app", "intents": plan})):
            return [(i["role"], i["target"], i["check"], i["from_steps"]) for i in E.compile_test_case(tc, story)]

    def test_the_result_of_the_first_step_is_checked_before_the_next_one(self):
        steps = ((OPEN, '"Add note" button is visible'), (HELP, '"How can we help?" is shown'))
        got = self.compile(*steps)
        self.assertEqual([(r, t) for r, t, _, _ in got], [("action", "page"), ("assertion", "Add note"), ("action", "Help"), ("assertion", "How can we help?")])
        self.assertEqual(got[1], ("assertion", "Add note", "visible", [1]))
        self.assertEqual(len(self.compile(*steps, story=STORY)), 3)         # a tracker's cases stay as they are

    def test_a_result_that_is_there_is_not_added_twice(self):
        plan = PLAN[:2] + [intent("assertion", [1, 2], "greeting", "visible", expected='The "How can we help?" text')]
        self.assertEqual(len(self.compile((OPEN, ""), (HELP, '"How can we help?" is shown'), plan=plan)), 3)

    def test_two_results_and_one_that_must_be_gone(self):
        got = self.compile((OPEN, ""), (HELP, 'The "How can we help?" message is shown, and "Note saved" is no longer visible.'))
        self.assertEqual(got[2:], [("assertion", "How can we help?", "visible", [2]), ("assertion", "Note saved", "hidden", [2])])

    def test_only_a_plain_result_is_added(self):
        for text in ('The row with "Jason" is shown', '"Saved" is shown in the "Status" column', 'The URL contains "/help"', "The page is visible",
                     '"{{order}}" is shown', '"Help" is enabled', 'The error for "Email" is displayed'):
            self.assertEqual(len(self.compile((OPEN, text), (HELP, ""))), len(self.compile((OPEN, text), (HELP, ""), story=STORY)), text)

    def test_a_saved_plan_without_the_result_is_made_again(self):
        case = {"title": "Help answers", "steps": [{"action": OPEN, "expected": '"Add note" button is visible'}, {"action": HELP, "expected": ""}]}
        plan = {"intents": [dict(i, inspection_source="context") for i in PLAN]}
        for story, reused in ((FILE, 0), (STORY, 1)):
            with mock.patch.object(E, "open", mock.mock_open(read_data=json.dumps({"cases": {E._case_fingerprint(case, "s", "l"): {"plan": plan}}})), create=True):
                self.assertEqual(E.split_cached_cases([{"story": story, "test_cases": [dict(case)]}], "out", "s", "l")[1], reused)


if __name__ == "__main__":
    unittest.main()
