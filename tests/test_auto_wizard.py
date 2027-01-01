"""Automation's four steps: when they move on, what can be clicked, what a
change redoes, the Check steps editor and writing the AI cases on their own."""
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    import flet as ft
    import auto_wizard as W
except Exception as exc:  # pragma: no cover - flet is installed on dev PCs
    ft = W = None

import automation_ai_source as ai_source
import strings


def _cases(sid):
    return [{"id": "AI-%s-1" % sid, "title": "Sign in",
             "steps": [{"index": 1, "action": "Open the “Home” page", "expected": "“Sign in” is shown"},
                       {"index": 2, "action": "Click “Sign in”", "expected": "“Welcome” is shown"}]}]


class App(types.SimpleNamespace):
    def __init__(self, folder, **kw):
        super().__init__(
            creds={}, active="automation", page=mock.MagicMock(width=1108), connected=True,
            auto_source_mode="ai", auto_site_url="", auto_login_url="", auto_login_user="",
            auto_login_pass="", auto_live_inspection=True, _auto_live_confirm=False,
            auto_local_path=folder, auto_git_url="", _auto_target="selenium",
            _auto_selected=[{"id": "S1", "title": "Sign in", "plan_id": 1}],
            _auto_buttons_ready=True, _auto_running=False, _auto_stop=False, project="P",
            _auto_plan_open=False, _auto_story_open=False, _auto_log=[])
        self.__dict__.update(kw)
        self.started, self.toasts, self.renders = [], [], 0

    def _bg(self, fn):
        self.started.append(fn)

    def ui_safe(self, fn):
        fn()

    def _toast(self, msg):
        self.toasts.append(msg)

    def render(self):
        self.renders += 1


def _walk(control, out):
    out.append(control)
    for name in ("content", "controls"):
        child = getattr(control, name, None)
        for one in child if isinstance(child, list) else [child]:
            if isinstance(one, ft.Control):
                _walk(one, out)
    return out


@unittest.skipIf(W is None, "flet not importable")
class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.app = App(self.folder)

    def build(self, **log):
        panels = {1: [ft.Container()], 2: [ft.Column([ft.TextField()])], 3: [ft.Container()]}
        self.body = W.build(self.app, panels, ft.Container(), ft.Container(), **log)
        return W.state(self.app)

    def texts(self, control):
        return [c.value for c in _walk(control, []) if isinstance(c, ft.Text)]

    def click(self, control, label):
        """The button showing ``label`` (gradient and outlined buttons differ)."""
        for c in _walk(control, []):
            if getattr(c, "on_click", None) and (getattr(c, "content", None) == label
                                                 or label in self.texts(c)):
                return c
        self.fail("no button %r" % label)


class Moving(Base):
    def test_picking_stories_starts_the_countdown_and_holds_while_the_picker_is_open(self):
        self.app._auto_buttons_ready, self.app._auto_selected = False, []
        st = self.build()
        self.assertFalse(st["armed"])
        self.app._auto_buttons_ready = True
        self.app._auto_selected = [{"id": "S1", "title": "Sign in"}]
        self.app._auto_story_open = True
        W.poke(self.app)
        self.assertTrue(st["armed"])
        self.assertTrue(W._busy(self.app))
        self.app._auto_story_open = False
        with mock.patch.object(W.time, "sleep"):
            self.app.started[-1]()
        self.assertEqual(st["step"], 2)

    def test_leaving_a_field_by_a_click_keeps_the_tab_or_button_under_the_cursor(self):
        """The press leaves the field first. New tabs at that moment lost the click."""
        st = self.build()
        W.go(self.app, 2)
        field = next(c for c in _walk(st["ui"]["panels"][2], []) if isinstance(c, ft.TextField))
        event = types.SimpleNamespace(control=field)
        self.app.auto_site_url = "https://x.example"
        for name in ("on_focus", "on_change"):
            getattr(field, name)(event)
        self.assertTrue(W._busy(self.app))
        before = st["ui"]["stepper"].content, st["ui"]["footer"].content
        field.on_blur(event)
        self.assertFalse(W._busy(self.app))             # the countdown goes on
        self.assertIs(st["ui"]["stepper"].content, before[0])
        self.assertIs(st["ui"]["footer"].content, before[1])

    def test_stay_here_and_a_step_already_passed_do_not_move_on(self):
        self.app._auto_selected = []
        self.app._auto_buttons_ready = False
        st = self.build()
        self.app._auto_buttons_ready = True
        self.app._auto_selected = [{"id": "S1", "title": "x"}]
        W.poke(self.app)
        stay = self.click(st["ui"]["footer"], strings.t("wz_stay"))
        stay.on_click(None)
        self.assertFalse(st["armed"])
        W.poke(self.app)
        self.assertFalse(st["armed"])
        W.go(self.app, 2)
        W.go(self.app, 1)                               # back
        self.app._auto_selected.append({"id": "S2", "title": "y"})
        W.poke(self.app)
        self.assertFalse(st["armed"], "a revisited step stays put")

    def test_website_needs_the_tick_and_output_takes_a_press(self):
        st = self.build()
        W.go(self.app, 2)
        self.app.auto_site_url = "https://x.example"
        W.poke(self.app)
        self.assertFalse(st["armed"])                   # not confirmed yet
        self.app._auto_live_confirm = True
        W.poke(self.app)
        self.assertTrue(st["armed"])
        W.go(self.app, 3)
        W.poke(self.app)
        self.assertFalse(st["armed"])
        self.assertIn(strings.t("wz_write"), self.texts(st["ui"]["footer"]))

    def test_only_steps_whose_earlier_answers_are_filled_can_be_opened(self):
        self.build()
        self.assertTrue(W.clickable(self.app, 2))
        self.assertFalse(W.clickable(self.app, 3))
        self.app.auto_site_url, self.app._auto_live_confirm = "https://x.example", True
        self.assertTrue(W.clickable(self.app, 3))
        self.assertFalse(W.clickable(self.app, 4))      # no AI cases yet
        ai_source.save(self.folder, {"S1": _cases("S1")}, {"S1": "Sign in"})
        self.assertTrue(W.clickable(self.app, 4))

    def test_going_back_says_what_is_redone(self):
        self.app.auto_site_url, self.app._auto_live_confirm = "https://x.example", True
        ai_source.save(self.folder, {"S1": _cases("S1")}, {"S1": "Sign in"})
        st = self.build()
        W.go(self.app, 4)
        W.go(self.app, 2)
        self.assertEqual(W.changed(self.app), [])
        self.app.auto_site_url = "https://staging.example"
        W.poke(self.app)
        self.assertEqual(W.changed(self.app), [2])
        shown = self.texts(st["ui"]["footer"])
        for key in ("wz_changed", "wz_kept", "wz_redo_site"):
            self.assertIn(strings.t(key), shown)
        self.assertFalse(st["armed"])

    def test_a_rejected_field_opens_its_step_once(self):
        self.app.auto_site_url, self.app._auto_live_confirm = "https://x.example", True
        self.app._auto_invalid = {"auto_local_path"}
        st = self.build()
        self.assertEqual(st["step"], 3)
        st["step"] = 2
        self.assertEqual(self.build()["step"], 2)

    def test_phone_log_opens_in_the_steps_place(self):
        st = self.build(log=ft.Container())
        ui = st["ui"]
        self.assertFalse(ui["log"].visible)
        self.click(ui["toggle"], strings.t("wz_show_log")).on_click(None)
        self.assertTrue(ui["log"].visible)
        self.assertFalse(ui["scroll"].visible)
        self.assertTrue(W._busy(self.app))
        self.click(ui["toggle"], strings.t("wz_hide_log")).on_click(None)
        self.assertTrue(ui["scroll"].visible)


class CheckSteps(Base):
    def setUp(self):
        super().setUp()
        self.app.auto_site_url, self.app._auto_live_confirm = "https://x.example", True
        ai_source.save(self.folder, {"S1": _cases("S1")}, {"S1": "Sign in"})
        self.build()
        W.go(self.app, 4)
        self.st = W.state(self.app)

    def saved(self):
        return [s["action"] for s in ai_source.load_saved(self.folder)["S1"][0]["steps"]]

    def press(self, tooltip, which=0):
        found = [c for c in _walk(self.st["ui"]["check"], [])
                 if isinstance(c, ft.IconButton) and c.tooltip == tooltip]
        found[which].on_click(None)

    def test_reorder_and_delete_are_saved_and_one_step_stays(self):
        self.press(strings.t("sr_down"), 0)
        self.assertEqual(self.saved(), ["Click “Sign in”", "Open the “Home” page"])
        self.press(strings.t("sr_delete"), 1)
        self.assertEqual(self.saved(), ["Click “Sign in”"])
        self.press(strings.t("sr_delete"), 0)
        self.assertEqual(self.saved(), ["Click “Sign in”"])
        self.assertIn(strings.t("wz_keep_one"), self.app.toasts)

    def test_an_added_step_is_saved_and_marked_new(self):
        self.click(self.st["ui"]["check"], strings.t("sr_add_step")).on_click(None)
        fields = [c for c in _walk(self.st["ui"]["check"], []) if isinstance(c, ft.TextField)]
        fields[0].value, fields[1].value = "Click “Help”", "“Help” is shown"
        self.click(self.st["ui"]["check"], strings.t("sr_save")).on_click(None)
        self.assertEqual(self.saved()[-1], "Click “Help”")
        self.assertIn(strings.t("wz_new"), self.texts(self.st["ui"]["check"]))

    def test_generate_sends_what_was_seen_and_leaves_out_unticked_cases(self):
        self.app._auto_running = True
        W.on_run(self.app, True)
        seen = W.accepted(self.app)
        self.assertEqual(list(seen), ["AI-S1-1"])
        self.assertTrue(self.st["ui"]["check"].disabled)
        box = [c for c in _walk(self.st["ui"]["check"], []) if isinstance(c, ft.Checkbox)][0]
        box.on_change(types.SimpleNamespace(control=types.SimpleNamespace(value=False)))
        self.assertEqual(W.drop_excluded(self.app, {"S1": _cases("S1")}), {"S1": []})

    def test_the_run_does_not_ask_again_about_cases_already_seen(self):
        import step_review
        import step_review_ui
        cases = ai_source.load_saved(self.folder)
        story = types.SimpleNamespace(id="S1", fields={"System.Title": "Sign in"})
        engine = types.SimpleNamespace(automation_issues=lambda steps: ["no steps"])
        with mock.patch.object(step_review_ui, "ask_review") as ask:
            out = step_review_ui.review_cases(self.app, engine, self.folder, [story], cases,
                                              lambda *a: None,
                                              accepted=step_review.fingerprint(cases))
        ask.assert_not_called()
        self.assertEqual(out, cases)


class WriteCases(Base):
    def test_writes_only_the_cases_then_opens_check_steps(self):
        self.app.auto_site_url, self.app._auto_live_confirm = "https://x.example", True
        st = self.build()
        W.go(self.app, 3)
        app = self.app
        app._apply_saved_ai_creds = lambda: True
        app._save_git_creds = app._reset_auto_retry_state = lambda: None
        app._auto_logmsg = lambda *a: None
        story = types.SimpleNamespace(id="S1", fields={"System.Title": "Sign in"})
        ops = types.SimpleNamespace(fetch_stories=lambda ids: [story])

        def fake(engine, folder, stories, log=None, should_stop=None):
            ai_source.save(folder, {"S1": _cases("S1")}, {"S1": "Sign in"})
            return {"S1": _cases("S1")}
        with mock.patch.object(W.backend_setup, "generation_ops", return_value=ops), \
                mock.patch.object(W.ai_source, "cases_for_stories", side_effect=fake), \
                mock.patch("automation.refresh_run_ui", return_value=True):
            W.write_cases(app)
            self.assertTrue(app._auto_running)
            self.assertTrue(st["writing"])
            app.started[-1]()
        self.assertFalse(app._auto_running)
        self.assertEqual(st["step"], 4)
        self.assertIn("AI-S1-1", st["accepted"])

    def test_a_failure_stays_on_output(self):
        self.app.auto_site_url, self.app._auto_live_confirm = "https://x.example", True
        st = self.build()
        W.go(self.app, 3)
        app = self.app
        app._apply_saved_ai_creds = lambda: True
        app._save_git_creds = app._reset_auto_retry_state = lambda: None
        app._auto_logmsg = lambda *a: None
        with mock.patch.object(W.backend_setup, "generation_ops", side_effect=RuntimeError("boom")), \
                mock.patch("automation.refresh_run_ui", return_value=True):
            W.write_cases(app)
            app.started[-1]()
        self.assertEqual(app._auto_result[0], "failed")
        self.assertEqual((st["step"], st["writing"], app._auto_running), (3, False, False))


class Strings(unittest.TestCase):
    def test_every_language_has_the_step_texts(self):
        for lang in ("ar", "fr", "tr", "es", "de", "nl"):
            missing = [k for k in strings._WIZARD_I18N["en"] if not strings._STRINGS[lang].get(k)]
            self.assertEqual(missing, [], lang)


if __name__ == "__main__":
    unittest.main()
