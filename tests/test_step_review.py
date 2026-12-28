"""Step review: flagged AI cases, safe suggestions, reorder / add step, and the
live walk asking when a step isn't on the page (fake browser, no AI)."""
import csv
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import flet as ft

import automation_ai_source as ai_source
import engine as E
import step_review
import step_review_ui
import strings


def story(sid="SHOP-1", criteria="The user can sign in.", title="Sign in"):
    return SimpleNamespace(id=sid, fields={
        "System.Title": title, "Microsoft.VSTS.Common.AcceptanceCriteria": criteria})


GOOD = [{"action": "Precondition: logged out on the “Login” page\nAction: Click “Sign in”",
         "expected": "The “Home” page is shown"}]
BAD = [{"action": "Precondition: logged out\nAction: Open the store and then add the item",
        "expected": ""}]


class Review(unittest.TestCase):
    def test_flags_unclear_cases_and_keeps_ready_ones(self):
        cases = {"SHOP-1": [{"id": "AI-SHOP-1-1", "title": "ok", "steps": GOOD},
                            {"id": "AI-SHOP-1-2", "title": "bad", "steps": BAD}]}
        report = step_review.review(E, [story()], cases)
        self.assertEqual((report["ready"], report["total"]), (1, 2))
        self.assertEqual([i["case_id"] for i in report["items"]], ["AI-SHOP-1-2"])
        kept = step_review.only_ready(cases, report)
        self.assertEqual([c["id"] for c in kept["SHOP-1"]], ["AI-SHOP-1-1"])

    def test_story_without_criteria_and_story_without_cases(self):
        cases = {"SHOP-1": [{"id": "1", "title": "ok", "steps": GOOD}], "SHOP-2": []}
        report = step_review.review(
            E, [story(criteria="<p>&nbsp;</p>"), story("SHOP-2")], cases)
        self.assertEqual(report["ready"], 0)
        self.assertTrue(report["items"][0]["no_criteria"])
        self.assertEqual(report["empty"], [("SHOP-2", "Sign in")])

    def test_every_reason_is_translated_in_every_language(self):
        reasons = ["no steps", "start state not stated (step 1 precondition)",
                   "9 steps — split into smaller cases", "step 1: more than one action",
                   "step 2: no expected result", "step 3: expected result is vague",
                   "step 4: no exact on-screen text — quote it", "step 5: not automatable (otp)"]
        for lang in strings._STRINGS:
            for reason in reasons:
                text = step_review.translate_issue(
                    reason, lambda k, **kw: strings._STRINGS[lang][k].format(**kw))
                self.assertNotEqual(text, reason, (lang, reason))
            self.assertEqual({k for k in strings._STRINGS[lang] if k.startswith("sr_")},
                             {k for k in strings._STRINGS["en"] if k.startswith("sr_")})


PAGE = [{"idx": 0, "tag": "input", "type": "email", "aria": "Email", "id": "email", "visible": True},
        {"idx": 1, "tag": "input", "type": "password", "aria": "Password", "id": "pw", "visible": True},
        {"idx": 2, "tag": "button", "type": "submit", "text": "Sign in", "id": "go", "visible": True},
        {"idx": 3, "tag": "button", "text": "Hidden", "id": "h", "visible": False}]


class Suggestions(unittest.TestCase):
    CASE = {"title": "Add to cart", "steps": [{"action": "Add item 42", "expected": ""}]}
    STORY = {"title": "Cart", "criteria": "Item 42 can be added."}

    def check(self, steps, have_creds=True, replaces=False):
        return step_review.validate({"steps": steps, "replaces": replaces}, PAGE,
                                    self.STORY, self.CASE, have_creds)

    def test_only_real_visible_elements_and_fitting_verbs(self):
        out = self.check([{"verb": "click", "idx": 99}, {"verb": "click", "idx": 3},
                          {"verb": "type", "idx": 2, "value": "x"},
                          {"verb": "delete", "idx": 2}, {"verb": "click", "idx": 2}])
        self.assertEqual([(s["verb"], s["label"]) for s in out["steps"]], [("click", "Sign in")])

    def test_values_are_never_invented(self):
        out = self.check([{"verb": "type", "idx": 0, "value": "john@shop.test"},
                          {"verb": "type", "idx": 0, "value": "42"},
                          {"verb": "type", "idx": 1, "value": "42"},
                          {"verb": "type", "idx": 1, "value": "{{APP_PASS}}"}])
        self.assertEqual([s["value"] for s in out["steps"]], ["", "42", "", "{{APP_PASS}}"])
        self.assertEqual(self.check([{"verb": "type", "idx": 0, "value": "{{APP_USER}}"}],
                                    have_creds=False)["steps"][0]["value"], "")

    def test_bad_answers_give_nothing(self):
        for raw in (None, [], {"steps": "x"}, {"steps": [None, {"idx": "a"}]}):
            self.assertEqual(step_review.validate(raw, PAGE, self.STORY, self.CASE, True)["steps"], [])


class Ordering(unittest.TestCase):
    STEPS = [{"index": 1, "action": "Precondition: home\nAction: add it", "expected": "“Cart” is shown"},
             {"index": 2, "action": "Click “Checkout”", "expected": "page"}]

    def test_new_steps_keep_the_confirmed_order(self):
        added = {}
        step_review.record_change(added, 1, None, ["A", None, "B"])
        out = step_review.merge_added(self.STEPS, added)
        self.assertEqual([s["action"] for s in out],
                         ["A", self.STEPS[0]["action"], "B", "Click “Checkout”"])
        self.assertEqual([s["index"] for s in out], [1, 2, 3, 4])
        self.assertEqual(out[0]["expected"], "")

    def test_replaced_step_moves_precondition_and_expected(self):
        added = {}
        step_review.record_change(added, 1, None, ["A", "B"])
        out = step_review.merge_added(self.STEPS, added)
        self.assertEqual(out[0]["action"], "Precondition: home\nAction: A")
        self.assertEqual((out[1]["action"], out[1]["expected"]), ("B", "“Cart” is shown"))

    def test_second_question_about_an_added_step(self):
        added = {}
        step_review.record_change(added, 1, None, ["A", None])
        step_review.record_change(added, 1, "A", ["Z", None])     # A was blocked
        self.assertEqual(added[1], ["Z", "A", None])

    def test_move(self):
        self.assertEqual(step_review.move([1, 2, 3], 2, -1), [1, 3, 2])
        self.assertEqual(step_review.move([1, 2, 3], 0, -1), [1, 2, 3])


class SavedFile(unittest.TestCase):
    def test_edit_apply_and_mark_keep_the_other_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            ai_source.save(tmp, {"S": [{"id": "c1", "title": "one", "steps": GOOD},
                                       {"id": "c2", "title": "two", "steps": BAD}]}, {"S": "Story"})
            ai_source.mark_issues(tmp, {"c2": "no expected result"})
            with open(ai_source.csv_path(tmp), encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([r["Needs Fix"] for r in rows], ["", "no expected result"])
            self.assertEqual(len(ai_source.load_saved(tmp)["S"]), 2)

            self.assertFalse(step_review.replace_case_steps(tmp, "c2", [{"action": " "}]))
            self.assertTrue(step_review.replace_case_steps(
                tmp, "c2", [{"action": "B", "expected": "b"}, {"action": "A", "expected": "a"}]))
            cases = ai_source.load_saved(tmp)["S"]
            self.assertEqual([s["action"] for s in cases[1]["steps"]], ["B", "A"])
            self.assertEqual(cases[0]["title"], "one")

            count = step_review.apply_to_saved(tmp, [{"story": {"id": "S"}, "test_cases": [
                {"id": "c2", "review_added": {1: ["New", None]}}]}])
            self.assertEqual(count, 1)
            self.assertEqual([s["action"] for s in ai_source.load_saved(tmp)["S"][1]["steps"]],
                             ["New", "B", "A"])


def buttons(control, found=None):
    """Every button in a dialog, by label or tooltip."""
    found = {} if found is None else found
    if isinstance(control, (list, tuple)):
        for c in control:
            buttons(c, found)
        return found
    if getattr(control, "on_click", None):
        label = getattr(control, "tooltip", None) or getattr(control, "content", None)
        if not isinstance(label, str):
            label = next((t for t in texts(control)), None)
        found.setdefault(label, []).append(control)
    for attr in ("content", "controls", "actions"):
        child = getattr(control, attr, None)
        if child is not None and not isinstance(child, str):
            buttons(child, found)
    return found


def texts(control):
    if isinstance(control, (list, tuple)):
        for c in control:
            yield from texts(c)
        return
    value = getattr(control, "value", None)
    if isinstance(control, ft.Text) and value:
        yield value
    for attr in ("content", "controls", "actions", "title"):
        child = getattr(control, attr, None)
        if isinstance(child, str):
            yield child
        elif child is not None:
            yield from texts(child)


class FakeApp:
    """Answers each dialog with the next scripted function."""
    _auto_stop = False

    def __init__(self, *script):
        self.script, self.seen = list(script), []

    def ui_safe(self, fn):
        fn()

    def _show_dialog(self, dlg):
        self.seen.append(dlg)
        self.script.pop(0)(dlg)

    def _close_dialog(self):
        pass


def press(label):
    def go(dlg):
        buttons(dlg)[label][0].on_click(None)
    return go


@mock.patch.object(ft.Column, "update", lambda self: None)
@mock.patch.object(ft.Text, "update", lambda self: None)
@mock.patch.object(ft.TextField, "update", lambda self: None)
class Dialogs(unittest.TestCase):
    def t(self, key, **kw):
        return strings.t(key, **kw)

    def context(self):
        return {"story": {"id": "S"}, "url": "https://shop.test/login?x=1",
                "case": {"title": "Add", "steps": [{"action": "Add the item", "expected": ""}]},
                "intent": action("Add the item")}

    def proposal(self, replaces=False):
        return {"replaces": replaces, "steps": [
            {"verb": "click", "value": "", "element": PAGE[2], "label": "Sign in"}]}

    def test_own_step_and_reorder_in_the_pause_dialog(self):
        def arrange(dlg):
            buttons(dlg)[self.t("sr_add_step")][0].on_click(None)   # before the blocked one
            field = [c for c in walk_controls(dlg) if isinstance(c, ft.TextField)][0]
            field.value = "Open the menu"
            buttons(dlg)[self.t("sr_up")][1].on_click(None)         # own step first
            buttons(dlg)[self.t("sr_use_order")][0].on_click(None)
        out = step_review_ui.ask_missing(FakeApp(arrange), self.context(), self.proposal())
        self.assertEqual(out["choice"], "apply")
        self.assertEqual(out["steps"][0], "Open the menu")
        self.assertEqual(out["steps"][1]["label"], "Sign in")
        self.assertIsNone(out["steps"][2])

    def test_replacing_suggestion_starts_without_the_blocked_step(self):
        out = step_review_ui.ask_missing(FakeApp(press(self.t("sr_use_order"))),
                                         self.context(), self.proposal(replaces=True))
        self.assertEqual(len(out["steps"]), 1)

    def test_stop_skip_and_continue(self):
        for key, choice in (("sr_stop", "stop"), ("sr_skip_case", "skip"), ("sr_continue", "continue")):
            out = step_review_ui.ask_missing(FakeApp(press(self.t(key))), self.context(),
                                             {"steps": [], "replaces": False})
            self.assertEqual(out["choice"], choice)

    def test_edit_dialog_reorders_adds_and_saves(self):
        def arrange(dlg):
            buttons(dlg)[self.t("sr_down")][0].on_click(None)
            buttons(dlg)[self.t("sr_add_step")][0].on_click(None)
            buttons(dlg)[self.t("sr_save")][0].on_click(None)
        out = step_review_ui.ask_edit(FakeApp(arrange), "case", [
            {"action": "one", "expected": "1"}, {"action": "two", "expected": "2"}])
        self.assertEqual([s["action"] for s in out], ["two", "one", ""])

    def test_review_edit_then_generate(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = {"SHOP-1": [{"id": "c1", "title": "bad", "steps": BAD}]}
            ai_source.save(tmp, cases, {"SHOP-1": "Sign in"})

            def fix(dlg):
                fields = [c for c in walk_controls(dlg) if isinstance(c, ft.TextField)]
                fields[0].value = GOOD[0]["action"]
                fields[1].value = GOOD[0]["expected"]
                buttons(dlg)[self.t("sr_save")][0].on_click(None)

            app = FakeApp(press(self.t("sr_edit_steps")), fix)
            out = step_review_ui.review_cases(app, E, tmp, [story()], cases, lambda *a: None)
            self.assertEqual(out["SHOP-1"][0]["steps"][0]["action"], GOOD[0]["action"])
            self.assertEqual(len(app.seen), 2)          # ready now: no third dialog

            stop = FakeApp(press(self.t("sr_stop")))
            self.assertIsNone(step_review_ui.review_cases(
                stop, E, tmp, [story(criteria="")], out, lambda *a: None))


def walk_controls(control):
    if isinstance(control, (list, tuple)):
        for c in control:
            yield from walk_controls(c)
        return
    yield control
    for attr in ("content", "controls"):
        child = getattr(control, attr, None)
        if child is not None and not isinstance(child, str):
            yield from walk_controls(child)


class FakeDriver:
    """Just enough of Selenium for the live walk: one login page."""
    current_url = "https://shop.test/login"
    title = "Login"
    window_handles = ["main"]
    current_window_handle = "main"

    def __init__(self):
        self.switch_to = mock.MagicMock()

    def execute_script(self, script, *args):
        if "readyState" in script:
            return "complete"
        return False

    def find_element(self, by, value):
        el = mock.MagicMock()
        el.is_displayed.return_value = el.is_enabled.return_value = True
        el.get_attribute.return_value = ""
        return el

    def find_elements(self, by, value):
        return []

    def __getattr__(self, name):
        return mock.MagicMock()


def action(target, verb="click", value=""):
    return {"role": "action", "verb": verb, "target": target, "keywords": [target],
            "kind": "button", "value": value, "check": "", "expected": "", "from_steps": [1]}


class LiveWalk(unittest.TestCase):
    def walk(self, on_missing):
        case = {"id": "c1", "title": "Add to cart",
                "steps": [{"index": 1, "action": "Add the item", "expected": ""}]}
        payload = [{"story": {"id": "S", "title": "Cart"}, "test_cases": [case]}]
        with mock.patch("selenium.webdriver.Chrome", return_value=FakeDriver()), \
                mock.patch.object(E, "_harvest_dom", return_value=[dict(e) for e in PAGE]), \
                mock.patch.object(E, "_harvest_errors", return_value=[]), \
                mock.patch.object(E, "compile_test_case", return_value=[action("Zebra basket")]), \
                mock.patch.object(E, "_match_step_to_element", return_value=(None, "none")), \
                mock.patch.object(E, "_tiebreak_with_ai", return_value=None), \
                mock.patch.object(E.time, "sleep"):
            E.explore_and_map(payload, {}, "https://shop.test/", cb=lambda *a, **k: None,
                              wait_secs=0, on_missing=on_missing)
        return case

    def plan(self, case):
        return [(i["target"], i["inspection_source"]) for i in case["inspection_plan"]["intents"]]

    def test_suggested_step_runs_in_place_of_the_blocked_one(self):
        def answer(ctx):
            step = {"verb": "click", "value": "", "element": PAGE[2], "label": "Sign in"}
            return {"choice": "apply", "steps": [step_review.to_intent(step, [1])]}
        case = self.walk(answer)
        self.assertEqual(self.plan(case), [("Click “Sign in”", "live")])
        self.assertEqual(case["review_added"], {1: ["Click “Sign in”"]})
        self.assertNotIn("_pick", case["inspection_plan"]["intents"][0])

    def test_blocked_step_is_retried_after_the_new_one_and_asks_are_limited(self):
        asked = []

        def answer(ctx):
            asked.append(ctx["intent"]["target"])
            if len(asked) > 1:
                return {"choice": "continue", "steps": []}
            step = {"verb": "click", "value": "", "element": PAGE[2], "label": "Sign in"}
            return {"choice": "apply", "steps": [step_review.to_intent(step, [1]), None]}
        case = self.walk(answer)
        self.assertEqual(asked, ["Zebra basket", "Zebra basket"])
        self.assertEqual(self.plan(case), [("Click “Sign in”", "live"), ("Zebra basket", "guess")])

        asked.clear()

        def forever(ctx):
            asked.append(1)
            return {"choice": "apply", "steps": [None, "Zebra basket again"]}
        self.walk(forever)
        self.assertEqual(len(asked), step_review.MAX_ASKS_PER_CASE)

    def test_skip_leaves_the_case_out(self):
        case = self.walk(lambda ctx: {"choice": "skip"})
        self.assertTrue(case["review_skipped"])
        self.assertNotIn("inspection_plan", case)
        self.assertEqual(step_review.drop_skipped(
            [{"story": {}, "test_cases": [case]}]), [])

    def test_without_a_handler_nothing_changes(self):
        case = self.walk(None)
        self.assertEqual(self.plan(case), [("Zebra basket", "guess")])
        self.assertNotIn("review_added", case)


if __name__ == "__main__":
    unittest.main()
