"""Found on a PC with Claude as the AI. Generate refused the right button, because Claude
had added other names it might have, and a case whose second result was never checked
counted as proven."""
import json
import unittest
from unittest import mock

import engine as E

FILE = {"id": "file-1", "title": "gen.csv"}


def el(idx, text, **k):
    return dict({"idx": idx, "tag": "button", "visible": True, "id": "", "text": text, "name": "", "role": "", "testid": "", "placeholder": "",
                 "aria": "", "aname": "", "type": "button", "cls": "", "svgicon": ""}, **k)


def act(target, *keywords):
    return {"role": "action", "verb": "click", "target": target, "keywords": list(keywords), "kind": "button", "value": "", "check": "",
            "expected": "", "from_steps": [1]}


def see(target, *keywords, n=1, **k):
    return dict({"role": "assertion", "verb": "", "target": target, "keywords": list(keywords), "kind": "text", "value": "", "check": "",
                 "expected": "", "from_steps": [n]}, **k)


class RightButton(unittest.TestCase):
    def found(self, intent, *texts):
        return [e["text"] for _, e in E._rank_candidates(intent, [el(n, t) for n, t in enumerate(texts)])]

    def test_other_names_for_the_button_dont_rule_it_out(self):
        names = ("Add note", "Add", "New note", "Save note", "Save")
        for target in ("add note button", "note button", "new note"):
            self.assertEqual(self.found(act(target, *names), "Add note", "Help"), ["Add note"], target)
        # the page already says "Note saved", or has a Save button for something else
        self.assertEqual(self.found(act("add note button", *names), "Add note", "Note saved", "Save settings"), ["Add note"])

    def test_the_action_the_step_names_is_still_required(self):
        self.assertEqual(self.found(act("save note button", "Save note", "Save", "Add note"), "Add note", "Save note"), ["Save note"])
        for target, *names, other in (("Add to cart button", "Add to cart", "Remove"), ("delete note button", "Delete note", "Add note"),
                                      ("note button", "Add note", "Remove note"), ("add note button", "Add note", "Delete", "Delete note"),
                                      ("save note button", "Save note", "Cancel note")):
            self.assertEqual(self.found(act(target, *names), other), [], (target, other))


BOTH = 'The help question is there and "Note saved" is gone'


class EveryResult(unittest.TestCase):
    def compile(self, expected, *plan, story=FILE):
        tc = {"title": "Help", "steps": [{"action": 'Click the "Help" button', "expected": expected}]}
        with mock.patch.object(E, "ai_complete", return_value=json.dumps({"page": "app", "intents": [act("Help", "Help"), *plan]})) as ai:
            got = E.compile_test_case(tc, story)
        self.prompt = ai.call_args.args[0]
        return [i for i in got if i["role"] == "assertion"], tc

    def test_what_must_be_gone_is_checked_when_the_ai_left_it_out(self):
        for said in (BOTH, 'The help question is shown, and "Note saved" disappears.', 'The help question is shown and "Note saved" is no longer there',
                     'The help question is displayed; the message "Note saved" is not visible'):
            for copied in ("", said):
                got, tc = self.compile(said, see("help question", "help", "How can we", "Need help", expected=copied))
                self.assertEqual([(i["target"], E._is_negative_assertion(i)) for i in got], [("help question", False), ("Note saved", True)], (said, copied))
                self.assertEqual(E.unchecked_results(got, tc["steps"]), [])

    def test_both_in_one_check_become_two(self):
        """Claude's own answer on the PC."""
        for story in (FILE, {"id": "12"}):
            got, tc = self.compile(BOTH, see("help question is shown and Note saved is gone", "help", "How can we", "Need help", expected=BOTH), story=story)
            self.assertEqual([(i["target"], i["keywords"], E._is_negative_assertion(i)) for i in got],
                             [("help question is shown", ["help", "How can we", "Need help"], False), ("Note saved", ["Note saved"], True)])
            self.assertEqual(E.unchecked_results(got, tc["steps"]), [])
            self.assertEqual(E._absent_phrase(got[1], tc["steps"]), "Note saved")
            self.assertEqual(E._split_by_quoted_expected(got[0], tc["steps"]), [])      # never looks for the text that must be gone

    def test_a_result_in_one_piece_stays_so(self):
        for text, parts in (("Name, email and phone are shown", 1), ("The page confirms that the note was saved", 1), ('"Terms, and more." is shown', 1),
                            ("The list is empty. The total shows 0.", 2), ("", 0), ("How can we help? is shown", 1),
                            ("How can we help? is shown. Saved! is gone", 2), ("تظهر الصفحة. يظهر النص", 2)):
            self.assertEqual(len(E._result_parts(text)), parts, text)

    def test_a_heading_is_found(self):
        """The AI names kinds of its own, here on the PC "heading"."""
        page = [{"idx": 0, "tag": "h1", "text": "My notes", "visible": True}, {"idx": 1, "tag": "button", "text": "Add", "visible": True}]
        for kind in ("heading", "title", "h1", "label", "image", "whatever"):
            got, _ = self.compile('"My notes" is shown', see("My notes", "My notes", kind=kind))
            self.assertEqual([el["tag"] for _, el in E._rank_candidates(got[0], page)], ["h1"], kind)
        got, _ = self.compile('"My notes" is shown', see("My notes", "My notes", kind="button"))
        self.assertEqual(E._rank_candidates(got[0], page), [])

    def test_it_is_not_added_twice(self):
        for check, expected in (("hidden", ""), ("", BOTH), ("", '"Note saved" is gone')):
            got, _ = self.compile(BOTH, see("help question", "help"), see("Note saved", "Note saved", check=check, expected=expected))
            self.assertEqual([(i["target"], E._is_negative_assertion(i)) for i in got], [("help question", False), ("Note saved", True)], (check, expected))

    def test_a_part_without_a_check_is_named(self):
        steps = [{"action": "a", "expected": "The help question is there and the saved message is gone."}]
        one = [see("help question", "help", "Need help", expected=steps[0]["expected"])]
        self.assertEqual(E.unchecked_results(one, steps), [(1, "the saved message is gone")])
        self.assertEqual(E.unchecked_results(one + [see("saved message", "saved", check="hidden")], steps), [])
        self.assertEqual(E.unchecked_results([], [{"action": "a", "expected": 'The "Orders and returns" page opens'}]), [(1, 'The "Orders and returns" page opens')])
        # in the AI's own words, or in another language: as many checks as parts
        two = [see("welcome text", "Hallo"), see("basket", "Korb")]
        self.assertEqual(E.unchecked_results(two, [{"action": "a", "expected": "The greeting is shown, and the cart is empty"}]), [])
        self.assertEqual(E.unchecked_results([], [{"action": "a", "expected": ""}]), [])
        arabic = [{"action": "a", "expected": "يظهر سؤال المساعدة وتختفي رسالة الحفظ"}]
        self.assertEqual(E.unchecked_results([see("سؤال المساعدة", "المساعدة")], arabic), [(1, "تختفي رسالة الحفظ")])

    def test_the_ai_is_asked_for_every_part(self):
        self.compile(BOTH, see("help question", "help"))
        self.assertIn("several assertions", self.prompt)
        self.assertNotIn("then 1-2 assertions TOTAL", self.prompt)

    def test_generate_says_it_at_the_end_also_for_a_case_that_is_reused(self):
        said = "The help question is there and the saved message is gone"
        tc = {"id": "GEN-3", "title": "Help", "steps": [{"action": "a", "expected": said}]}
        plan = dict(see("help question", "help"), live_locator={"by": "id", "value": "q"}, inspection_source="live")
        tc["inspection_plan"] = {"schema_version": 1, "case_type": "interaction", "page_context": "app", "intents": [plan]}
        log = []
        with mock.patch.object(E, "build_selfhealing_project", return_value=None):
            E.generate_and_push_selfhealing("x", [{"story": FILE, "test_cases": [tc]}], "http://x/", cb=lambda m, tone="dim": log.append((m, tone)))
        said = [m for m, tone in log if tone == "warn" and "the saved message is gone" in m]
        self.assertEqual(len(said), 1, log)
        self.assertIn("Help", said[0])


if __name__ == "__main__":
    unittest.main()
