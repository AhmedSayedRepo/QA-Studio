"""The "Explore the site" dialog, driven through its real controls with a fake
crawl, AI and tracker. Nothing is saved without a press."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backend_setup as B  # noqa: E402
import business_rules as R  # noqa: E402
import claude_run as R_  # noqa: E402
import site_explorer as X  # noqa: E402
import strings  # noqa: E402
from test_failures_ui import walk  # noqa: E402
from test_site_explorer import HOME, S, case  # noqa: E402

try:
    import flet as ft
    import site_explorer_ui as U
except Exception:  # pragma: no cover - flet is installed on dev PCs
    U = None

PAGE = {"url": S + "/", "title": "Shop", "headings": ["Welcome"], "menu": ["Orders"], "links": [], "forms": [], "buttons": []}


@unittest.skipIf(U is None, "flet not importable")
class Dialog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.explored, self.wrote, self.look, self.asked, self.uncovered, self.misfits = [], [], [], [], [], []
        self.add = False
        cases = [dict(case("One", HOME), check=False), dict(case("Two", HOME), check=True)]
        site = {"pages": [PAGE], "broken": [], "timed_out": False}
        for where, name, fn in (
                (X, "explore", lambda *a, **k: self.explored.append(a) or self.look.append(k["look_for"]) or site),
                (X, "write_cases", lambda *a, **k: self.asked.append(k) or {"cases": cases, "repeated": 0, "dropped": 0, "error": "", "uncovered": self.uncovered, "misfits": self.misfits,
                                                                                "in_file": int(self.add), "add": self.add}),
                (X, "save_to_tracker", lambda ops, p, plan, story, c: self.wrote.append((plan, story, [x["title"] for x in c]))
                 or {"created": ["T-1"], "existed": 0, "failed": []}),
                (B, "generation_ops", lambda app: None), (B, "fetch_plans", lambda app, p: [{"id": 7, "name": "P"}]),
                (B, "fetch_stories_for_plan", lambda app, p: [{"id": 12, "title": "Story"}])):
            p = mock.patch.object(where, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.app = app = types.SimpleNamespace(
            auto_site_url=S, auto_login_url="", auto_login_user="demo", auto_login_pass="pw", auto_test_case_file="", creds={},
            project="P", connected=True, readonly=False, _plans=None, shown=[], toasts=[], files=[], key=True)
        app._apply_saved_ai_creds = lambda: app.key
        app._save_git_creds = app._close_dialog = lambda: None
        app._auto_project_dir = lambda: self.dir.name
        app._bg = app.ui_safe = lambda fn: fn()
        app._toast, app._show_dialog, app._set_auto_test_case_file = app.toasts.append, app.shown.append, app.files.append

    def open(self):
        U.open_explorer(self.app)

    def test_the_mailbox_for_codes(self):
        import sign_in_mail as M
        self.open()
        def press(problem=None):
            with mock.patch.object(M.Mailbox, "mark", side_effect=problem):
                self.press("mc_test")
            return self.texts()
        self.assertIn(strings.t("mc_need"), press())
        for c in self.controls():
            if isinstance(c, ft.TextField) and c.label in (strings.t("mc_user"), strings.t("mc_pass")):
                self.assertEqual(bool(c.password), c.label == strings.t("mc_pass"))
                c.on_change(types.SimpleNamespace(control=types.SimpleNamespace(value="abcd efgh ijkl mnop" if c.password else "qa@example.com")))
        self.assertIn(strings.t("mc_ok"), press())
        self.assertIn(strings.t("sx_code_mailbox", err="imap.example.com: no"), press(M.MailProblem("imap.example.com: no")))
        self.press("sx_start")
        login = self.explored[0][1]
        self.assertEqual((login["mail_user"], login["mail_pass"], login["sms_code"]), ("qa@example.com", "abcdefghijklmnop", ""))

    def test_the_codes_title_follows_the_fields(self):
        self.open()
        head = next(c for c in self.controls() if isinstance(c, ft.Row)
                    and any(isinstance(x, ft.Text) and x.value == strings.t("mc_title") for x in c.controls))
        field = next(c for c in self.controls() if isinstance(c, ft.TextField) and c.label == strings.t("mc_sms"))
        for typed, says in (("", "wz_off"), ("123456", "wz_on"), ("", "wz_off")):
            field.value = typed
            field.on_change(types.SimpleNamespace(control=field))
            self.assertEqual(self.app.auto_sms_code, typed)
            self.assertIn(strings.t(says), [x.value for x in head.controls if isinstance(x, ft.Text)])

    def controls(self):
        return list(walk(self.app.shown[-1]))

    def texts(self):
        return " ".join(str(c.value) for c in self.controls() if isinstance(c, ft.Text))

    def press(self, key, **kw):
        label = strings.t(key, **kw)
        for c in self.controls():
            if getattr(c, "on_click", None) and any(isinstance(x, ft.Text) and x.value == label or x == label
                                                    for x in list(walk(c)) + [getattr(c, "content", None), getattr(c, "text", None)]):
                return c.on_click(types.SimpleNamespace(control=c))
        self.fail("no button %r" % label)

    def titles(self, n):
        return [c["title"] for c in X.cases_of(self.app.files[n])]

    def test_it_explores_only_when_started_and_with_an_ai_key(self):
        self.open()
        self.assertEqual(self.explored, [])
        self.app.key = False
        self.press("sx_start")
        self.assertEqual(self.explored, [])
        self.assertIn(strings.t("sx_need_ai"), self.texts())

    def test_the_ticked_cases_become_the_automation_file(self):
        self.open()
        self.press("sx_start")
        self.assertEqual(self.app.files, [])
        self.press("sx_to_file")
        self.assertEqual(self.titles(0), ["One"])       # "Two" needs a look first

    def test_a_result_is_still_there_when_the_dialog_opens_again(self):
        self.open()
        self.press("sx_start")
        self.open()
        self.assertIn("One", self.texts())

    def test_it_opens_again_in_the_look_and_language_of_now(self):
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)
        self.addCleanup(U.T.apply_theme, U.T.MODE)
        U.T.apply_theme("dark")
        self.open()
        self.press("sx_start")
        seen = self.app._site_explorer
        seen.picked = [False, True]
        U.T.apply_theme("light")
        strings.set_ui_lang("ar")
        self.open()
        self.assertIn(strings.t("sx_results"), self.texts())
        self.assertIn(strings.t("sx_keep", n=1, total=2), self.texts())     # the ticks stay
        self.assertEqual({c.color for c in self.controls() if isinstance(c, ft.Text) and c.value in (seen.title.value, "\u2066One\u2069")}, {U.T.INK})
        seen.running = True
        seen._progress("Page 3")
        strings.set_ui_lang("en")
        self.open()
        self.assertIn("Page 3", self.texts())
        self.assertIn(strings.t("sx_stop"), str([getattr(c, "value", "") or getattr(c, "content", "") for c in self.controls()]))

    def test_the_tracker_is_written_once_and_only_after_a_story_is_picked(self):
        self.open()
        self.press("sx_start")
        self.press("sx_to_tracker", where=B.case_store_label(self.app))
        plan, story = [c for c in self.controls() if isinstance(c, ft.Dropdown)]
        plan.on_select(types.SimpleNamespace(control=types.SimpleNamespace(value="7")))
        story.on_select(types.SimpleNamespace(control=types.SimpleNamespace(value="12")))
        self.assertEqual(self.wrote, [])
        self.press("sx_write_n", n=1)
        self.assertEqual(self.wrote, [(7, 12, ["One"])])

    # ── with Claude instead of an AI key ──
    def with_claude(self, write=None):
        """Claude is chosen in Settings. The questions go to a stand-in."""
        self.ends, self.opened, self.copied = [], [], []
        ends = self.ends

        class Writer:
            kind, idle = "site_explore", False

            def __init__(self, on_idle=None):
                pass

            def ask(self, prompt, kind, images, stopped, on_seen, hide):
                on_seen()
                return None if stopped() else "{}"

            finish = staticmethod(ends.append)
        self.app.__dict__.update(creds={"ai_source": "claude"}, _auto_running=False, _auto_stop=False, page=types.SimpleNamespace(overlay=[], update=lambda: None),
                                 _apply_saved_ai_creds=lambda: R_.on(self.app))
        self.addCleanup(setattr, U.E, "AI_ROUTE", None)
        R_.install(self.app)
        self.app._open_url = self.opened.append
        self.app._copy_text_to_clipboard = lambda text, said="": self.copied.append(text)
        patches = [mock.patch.object(R_.claude_writer, "Writer", Writer), mock.patch.object(R_.claude_link, "available", lambda: True)]
        if write:
            patches.append(mock.patch.object(X, "write_cases", write))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.open()

    def test_claude_writes_the_cases_without_an_ai_key(self):
        self.with_claude()
        self.press("sx_start")
        self.assertEqual(len(self.explored), 1)
        self.assertIn("One", self.texts())
        self.assertEqual(self.app.files, [])            # still the user's choice
        self.assertEqual(len(self.ends), 1)
        self.assertIn("2 test cases", self.ends[0])

    def test_while_claude_writes_the_dialog_says_what_to_do(self):
        shown = []

        def write(pages, ask, **k):
            shown.append(self.texts())
            self.press("sx_claude_open")
            self.press("sx_claude_copy")
            ask("prompt")
            raise RuntimeError("no luck")
        self.with_claude(write)
        self.press("sx_start")
        message = strings.t("cg_message")
        self.assertIn(message, shown[0])
        self.assertEqual(self.copied, [message])
        self.assertTrue(self.opened[0].startswith("claude://claude.ai/new?q="))
        self.assertNotIn(" ", self.opened[0])
        self.assertIn("no luck", self.ends[0])          # Claude hears of it too
        self.assertIn("no luck", self.texts())

    def test_the_message_follows_when_the_dialog_is_closed(self):
        """Inside the dialog while it is open, over the screen after that."""
        def write(pages, ask, **k):
            route = self.app._claude_route
            route.writer.idle = True
            R_.paint(self.app)
            self.assertEqual(self.app.page.overlay, [])
            self.app._site_explorer._close()
            self.assertEqual(len(self.app.page.overlay), 1)
            self.open()                                             # and back into the dialog
            self.assertIn(strings.t("cg_message"), self.texts())
            self.assertEqual(self.app.page.overlay, [])
            raise RuntimeError("enough")
        self.with_claude(write)
        self.press("sx_start")
        self.assertIn("enough", self.ends[0])

    def test_the_secret_signs_in_and_a_code_is_not_a_secret(self):
        self.open()
        field = next(c for c in self.controls() if getattr(c, "label", "") == strings.t("auto_lbl_otp_secret"))
        field.value = "123456"
        self.press("sx_start")
        self.assertEqual(field.error, strings.t("sx_bad_secret"))
        field.value, field.error, seen = "otpauth://totp/a?secret=JBSWY3DPEHPK3PXP", None, []

        def explore(url, login, *a, **k):
            seen.append(login["otp_secret"])
            raise X.CannotExplore("in English", "code_refused")
        with mock.patch.object(X, "explore", explore):
            self.press("sx_start")
        self.assertEqual((seen, self.app.auto_otp_secret), (["JBSWY3DPEHPK3PXP"], "JBSWY3DPEHPK3PXP"))
        self.assertIn(strings.t("sx_code_refused"), self.texts())

    def test_stop_is_not_a_failure(self):
        """Pressed while a question is open: about the rules, or for the cases."""
        empty = {"cases": [], "repeated": 0, "dropped": 0, "error": "", "uncovered": [], "misfits": [], "in_file": 0, "add": False}
        stop = lambda: setattr(self.app._site_explorer, "stopping", True)       # noqa: E731
        self.with_claude(write=lambda *a, **k: stop() or empty)
        for rules_question in (True, False):
            self.app.__dict__.pop("_site_explorer", None)
            self.open()
            self.app._site_explorer.documents = [("BRD.txt", "A rule.")]
            with mock.patch.object(R, "find_rules", lambda *a, **k: (stop() if rules_question else None) or {"rules": [], "look_for": [], "cut": False}):
                self.press("sx_start")
            self.assertEqual(len(self.explored), 0 if rules_question else 1)    # the site isn't opened for nothing
            self.assertIn(strings.t("sx_stopped"), self.texts())
            self.assertNotIn(strings.t("sx_failed", err=""), self.texts())
            self.assertIn(strings.t("sx_intro"), self.texts())                  # ready to start again
            self.assertIn("The user stopped it", self.ends[-1])
            self.assertFalse(self.app._site_explorer.running)

    def test_stop_keeps_the_cases_written_so_far(self):
        whole = X.write_cases
        self.with_claude(write=lambda *a, **k: setattr(self.app._site_explorer, "stopping", True) or whole(*a, **k))
        self.press("sx_start")
        self.assertIn("One", self.texts())
        self.assertIn(strings.t("sx_stopped"), self.texts())
        self.assertIn("2 test cases", self.ends[-1])

    def test_where_claude_cannot_connect_the_key_is_needed(self):
        self.with_claude()
        with mock.patch.object(R_.claude_link, "available", lambda: False):
            self.press("sx_start")
        self.assertEqual(self.explored, [])
        self.assertIn(strings.t("sx_need_ai"), self.texts())

    def test_a_viewer_gets_no_tracker_button(self):
        self.app.readonly = True
        self.open()
        self.app._site_explorer._work()
        self.assertNotIn(strings.t("sx_to_tracker", where=B.case_store_label(self.app)), self.texts() + str(
            [getattr(c, "content", "") for c in self.controls()]))

    # ── with a story or a BRD ──
    def rules(self, *rules, cut=False):
        """The picked story read, and the AI's rules, without a tracker or an AI."""
        self.read, self.asked_for = [], []
        for name, fn in (("read_stories", lambda app, st: self.read.append([s["id"] for s in st]) or [(s["id"], "text") for s in st]),
                         ("existing_titles", lambda app, st: ["Already there"]),
                         ("find_rules", lambda docs, ask, **k: self.asked_for.append((docs, k["hide"]))
                          or {"rules": list(rules), "look_for": ["orders"], "cut": cut})):
            p = mock.patch.object(R, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def test_the_story_picked_in_the_source_step_is_used(self):
        rule = {"rule": "Orders are listed", "from": "12", "why": "", "what": ""}
        self.rules(rule)
        self.uncovered.append(rule)
        self.app._auto_selected = [{"id": 12, "title": "Orders", "plan_id": 7}]
        self.open()
        self.assertIn("[12] Orders", self.texts())
        self.press("sx_start")
        self.assertEqual((self.read, self.look), ([[12]], [["orders"]]))
        self.assertEqual(self.asked_for[0], ([(12, "text")], ("demo", "pw")))
        self.assertEqual((self.asked[0]["rules"], self.asked[0]["existing"]), ([rule], ["Already there"]))
        self.assertIn("12: Orders are listed", self.texts())
        self.press("sx_to_tracker", where=B.case_store_label(self.app))         # its plan and story are filled in, not written
        plan, story = [c for c in self.controls() if isinstance(c, ft.Dropdown)]
        self.assertEqual((plan.value, story.value, self.wrote), ("7", "12", []))

    def test_a_rule_without_a_case_says_why_and_offers_the_option_it_needs(self):
        self.rules({"rule": "r", "from": "12"})
        self.uncovered += [{"rule": "Saving says so", "from": "BRD", "why": "form", "what": ""}, {"rule": "Refunds", "from": "BRD", "why": "page", "what": ""}]
        self.app._auto_selected = [{"id": 12, "title": "Orders", "plan_id": 7}]
        self.open()
        self.press("sx_start")
        for why in ("sx_why_form", "sx_why_page"):
            self.assertIn(strings.t(why), self.texts())
        self.press("sx_with_forms")
        self.assertEqual(len(self.explored), 1)             # nothing starts by itself
        self.press("sx_start")
        self.assertEqual([k["forms"] for k in self.asked], [False, True])

    def test_a_dropped_case_names_what_was_wrong(self):
        self.rules({"rule": "r", "from": "12"})
        self.uncovered += [{"rule": "Refunds", "from": "BRD", "why": "unknown", "what": '"Refund"'}, {"rule": "Speed", "from": "BRD", "why": "step", "what": "Wait an hour"},
                           {"rule": "Odd", "from": "BRD", "why": "step", "what": ""}]
        self.misfits += [{"title": "Export", "why": "unknown", "what": S + "/export"}]
        self.app._auto_selected = [{"id": 12, "title": "Orders", "plan_id": 7}]
        self.open()
        self.press("sx_start")
        for text in (strings.t("sx_why_unknown", what='"Refund"'), strings.t("sx_why_step", what="Wait an hour"), strings.t("sx_why_none"),
                     "Export " + strings.t("sx_why_unknown", what=S + "/export")):
            self.assertIn(text, self.texts())

    def test_exploring_again_keeps_the_cases_of_the_selected_file(self):
        rule = {"rule": "r", "from": "12"}
        self.rules(rule, dict(rule, rule="s"))
        self.app._auto_selected = [{"id": 12, "title": "Orders", "plan_id": 7}]
        self.app.auto_source_mode = "file"
        self.app.auto_test_case_file = X.save(self.dir.name, [dict(case("Old", HOME), rule="12: r", source="12")])
        self.open()
        self.add, path = True, self.app.auto_test_case_file
        self.press("sx_start")
        self.assertEqual(([c["title"] for c in self.asked[0]["saved"]], self.asked[0]["existing"], self.asked[0]["signed_in"]), (["Old"], ["Already there"], True))
        self.assertIn(strings.t("sx_in_file", n=1), self.texts())
        self.assertIn(strings.t("sx_add", file=os.path.basename(path)), self.texts())
        self.press("sx_to_file")
        self.assertEqual((self.app.files, self.titles(0)), ([path], ["Old", "One"]))

    def test_each_reason_has_its_words(self):
        self.rules({"rule": "r", "from": "12"})
        self.uncovered += [{"rule": w, "from": "BRD", "why": w, "what": "W-%s" % w} for w in ("part", "exists", "other")]
        self.app._auto_selected = [{"id": 12, "title": "Orders", "plan_id": 7}]
        self.open()
        self.press("sx_start")
        for w in ("part", "exists", "other"):
            self.assertIn("W-" + w, strings.t("sx_why_" + w, what="W-" + w))
            self.assertIn(strings.t("sx_why_" + w, what="W-" + w), self.texts())

    def file(self, name, *cases):
        path = os.path.join(self.dir.name, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            X._write(f, [dict(c, rule="R", source="BRD.pdf") for c in cases])
        return path

    def test_the_cases_are_written_in_the_language_picked_now(self):
        """Setup changes the language for the session; the engine hears of it only when a run starts."""
        with mock.patch.object(U.E, "OUTPUT_LANG", "en"):
            for lang, name in (("ar", "Arabic"), ("fr", "French"), ("en", "English")):
                self.app.lang, self.app.run_lang = "en", lang
                self.app._site_explorer = None
                self.open()
                self.press("sx_start")
                self.assertEqual(self.asked[-1]["language"], name)
            self.assertEqual(U.E.OUTPUT_LANG, "en")         # a run that is going keeps its own

    def test_another_file_is_not_said_to_have_the_rules(self):
        self.app.auto_source_mode, self.add = "file", True
        self.app.auto_test_case_file = first = self.file("first.csv", case("One", HOME))
        self.app._auto_selected, self.uncovered = [], []
        self.open()
        self.press("sx_start")
        self.app._site_explorer.found["rules"] = 3
        self.app._site_explorer._results()
        claims = [strings.t("sx_in_file", n=1), strings.t("sx_add", file="first.csv"), strings.t("sx_covered", n=3, total=3)]
        other = strings.t("sx_other_file", file="first.csv")
        self.open()
        for text in claims:
            self.assertIn(text, self.texts())
        self.assertNotIn(other, self.texts())

        self.app.auto_test_case_file = second = self.file("second.csv", case("Mine", HOME))
        self.open()                                         # the cases aren't saved yet: they stay
        for text in claims + ["second.csv"]:
            self.assertNotIn(text, self.texts())
        self.assertIn(other, self.texts())
        self.assertTrue(self.app._site_explorer.found["cases"])
        self.press("sx_to_file")
        self.assertEqual([c["title"] for c in X.cases_of(second)], ["Mine"])
        self.assertNotIn(self.app.files[-1], (first, second))

        self.app.auto_test_case_file = first
        self.open()
        self.assertIn(claims[0], self.texts())
        self.app.auto_test_case_file = second
        self.app._site_explorer.found["cases"] = []         # nothing to lose: from the start
        self.open()
        self.assertIn(strings.t("sx_intro"), self.texts())

    def test_a_story_can_be_left_out(self):
        self.rules()
        self.app._auto_selected = [{"id": 12, "title": "Orders", "plan_id": 7}]
        self.open()
        [c for c in self.controls() if getattr(c, "tooltip", None) == strings.t("sx_leave_out")][0].on_click(None)
        self.press("sx_start")
        self.assertEqual((self.read, self.asked_for), ([], []))

    def test_a_brd_is_attached_and_one_that_cannot_be_read_is_said(self):
        self.rules()
        brd, old = (os.path.join(self.dir.name, n) for n in ("brd.txt", "old.doc"))
        for path in (brd, old):
            with open(path, "w", encoding="utf-8") as f:
                f.write("An order needs an address.")
        self.open()
        for path in (old, brd):
            with mock.patch.object(U.image_assets, "choose_file", lambda app, title, kinds, ready, on_error=None: ready(path)):
                self.press("sx_attach")
            if path == old:
                self.assertIn(strings.t("sx_doc_type", name="old.doc"), self.texts())
        self.assertNotIn(strings.t("sx_doc_type", name="old.doc"), self.texts())
        self.press("sx_start")
        self.assertEqual(self.asked_for[0][0], [("brd.txt", "An order needs an address.")])
        self.assertIn(strings.t("sx_no_rules"), self.texts())

    def test_the_saved_file_becomes_the_source(self):
        self.app.auto_source_mode = "backend"
        self.open()
        self.press("sx_start")
        self.press("sx_to_file")
        self.assertEqual(self.app.auto_source_mode, "file")

    def test_a_failure_is_said_in_words(self):
        self.open()
        with mock.patch.object(X, "explore", side_effect=X.CannotExplore("Signing in didn't work")):
            self.press("sx_start")
        self.assertIn("Signing in didn't work", self.texts())
        self.assertFalse(self.app._site_explorer.running)


if __name__ == "__main__":
    unittest.main()
