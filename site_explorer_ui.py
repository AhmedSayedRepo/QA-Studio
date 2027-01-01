"""The "Explore the site" dialog: where to look, what was found, and the test
cases to keep, as a file for the Automation screen or in the tracker."""
import os
from urllib.parse import quote

import flet as ft

import auto_wizard
import backend_setup
import business_rules
import claude_run
import engine as E
import image_assets
import sign_in_code
import sign_in_code_ui
import site_explorer as X
import strings
import theme as T
from failures_ui import _box, _dropdown, _refresh, _text
from ui import ghost_btn, green_btn, primary_btn

LIMITS = (10, 25, 50)


class _Stopped(Exception):
    """The user stopped it before there was a test case."""


def open_explorer(app):
    """A run that is going, or its result, is still there when the dialog opens again."""
    seen = app.__dict__.get("_site_explorer") or _Explorer(app)
    app._site_explorer = seen
    if not seen.running and (not seen.found or seen._other_file() and not seen.found["cases"]):
        seen.without = set()
        seen._setup()           # with what the Automation screen says now
    elif seen.look != (T.MODE, strings.UI_LANG) or not seen.running and seen._other_file() != seen.said_other:
        seen._progress(seen.now.value) if seen.running else seen._results()     # another look, language or file meanwhile
    seen.show()


def _field(label, value, **kw):
    return ft.TextField(value=value or "", label=label, text_size=12.5, dense=True, filled=True, fill_color=T.CARD_2,
                        border_color=T.BORDER, focused_border_color=T.VIOLET, border_radius=T.R, **kw)


def _why(item):
    """Why a rule has no test case, or why a case was dropped."""
    why = item["why"] if item["what"] or item["why"] in ("form", "page") else "none"
    return strings.t("sx_why_" + why, what=item["what"])


def claude_message(app, more=()):
    """What to do, the message to send in Claude's app, and the buttons for it."""
    message = strings.t("cg_message")
    return ft.Column([
        _text(strings.t("cg_send"), color=T.INK), _text(message, 13, T.INK, True, selectable=True),
        ft.Row([ghost_btn(strings.t("sx_claude_open"), icon=ft.Icons.OPEN_IN_NEW,
                          on_click=lambda e: app._open_url("claude://claude.ai/new?q=" + quote(message, safe=""))),
                ghost_btn(strings.t("sx_claude_copy"), icon=ft.Icons.COPY_ALL_OUTLINED,
                          on_click=lambda e: app._copy_text_to_clipboard(message, strings.t("sx_claude_copied"))), *more],
               spacing=8, run_spacing=8, wrap=True)],
        spacing=8, tight=True)


def claude_box(app, skip=None):
    """claude_message over the screen that is open, in its lower corner."""
    more = [ghost_btn(strings.t("cg_skip"), icon=ft.Icons.SKIP_NEXT_OUTLINED, on_click=skip)] if skip else []
    return ft.Container(claude_message(app, more), width=440, padding=16, bgcolor=T.MENU, border_radius=T.R,
                        border=ft.Border.all(1, T.VIOLET), bottom=20, **{"left" if strings.ui_is_rtl() else "right": 20},
                        shadow=ft.BoxShadow(blur_radius=24, color=ft.Colors.with_opacity(.25, ft.Colors.BLACK)))


class _Explorer:
    def __init__(self, app):
        self.app = app
        self.title = _text("", 16, T.INK, True, expand=True)
        self.body = ft.Container(width=720)
        self.running = self.stopping = False
        self.claude = self.visible = False      # Claude writes the cases, not the AI key. The dialog is open
        self.limit, self.forms = 25, False
        self.found = None
        self.compared = ""              # the test-case file that the result knows about
        self.said_other = False
        self.documents = []             # [(file name, text)]
        self.without = set()            # ids of picked stories to leave out
        self._setup()

    def _close(self, e=None):
        self.visible = False
        self.app._close_dialog()
        if self.claude:
            claude_run.paint(self.app)          # its message to send, over the screen now

    def show(self):
        self.visible = True
        self.app._show_dialog(ft.AlertDialog(
            modal=True, scrollable=True, content=self.body,
            title=ft.Row([ft.Icon(ft.Icons.TRAVEL_EXPLORE, size=20, color=T.VIOLET), self.title,
                          ft.IconButton(ft.Icons.CLOSE, icon_size=18, icon_color=T.INK_3, tooltip=strings.t("ft_close"),
                                        on_click=self._close)], spacing=10)))
        if self.claude:
            claude_run.paint(self.app)          # the dialog has the message now, not the corner of the screen

    def _put(self, title, *controls):
        self.look = (T.MODE, strings.UI_LANG)
        self.title.value, self.title.color = title, T.INK
        self.body.content = ft.Column(list(controls), spacing=12, tight=True,
                                      horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        _refresh(self.title, self.body)

    # ── what it should do ─────────────────────────────────────────────────
    def _stories(self):
        """The stories picked in the first Automation step."""
        app = self.app
        if not backend_setup.tracker_available(app):
            return []
        return [s for s in getattr(app, "_auto_selected", None) or [] if s["id"] not in self.without]

    def _rules_box(self):
        said, chips = _text("", 12, T.RED, visible=False), ft.Row([], spacing=8, run_spacing=8, wrap=True)

        def chip(icon, text, drop):
            def gone(e):
                drop()
                draw()
            return ft.Container(ft.Row([ft.Icon(icon, size=15, color=T.VIOLET), _text(text, 12, T.INK),
                                        ft.IconButton(ft.Icons.CLOSE, icon_size=14, icon_color=T.INK_3, width=26, height=26, padding=0,
                                                      tooltip=strings.t("sx_leave_out"), on_click=gone)], spacing=6, tight=True),
                                bgcolor=T.VIOLET_SOFT, border_radius=T.R, padding=ft.Padding.only(left=10, right=4, top=2, bottom=2))

        def draw():
            chips.controls = [chip(ft.Icons.BOOKMARK_OUTLINE, "[%s] %s" % (s["id"], (s.get("title") or "")[:60]),
                                   lambda s=s: self.without.add(s["id"])) for s in self._stories()]
            chips.controls += [chip(ft.Icons.DESCRIPTION_OUTLINED, d[0], lambda d=d: self.documents.remove(d)) for d in self.documents]
            if not chips.controls and backend_setup.tracker_available(self.app) and not getattr(self.app, "_auto_selected", None):
                chips.controls = [_text(strings.t("sx_pick_story"), 12)]
            self.app.ui_safe(lambda: _refresh(chips, said))

        def add(path):
            def work():
                said.visible, said.value, said.color = True, strings.t("sx_loading"), T.INK_2
                self.app.ui_safe(lambda: _refresh(said))
                try:
                    text = business_rules.read_file(path)
                    self.documents = [d for d in self.documents if d[0] != os.path.basename(path)] + [(os.path.basename(path), text)]
                    said.visible = False
                except business_rules.CannotRead as exc:
                    said.value, said.color = self._cannot_read(exc), T.RED
                draw()
            self.app._bg(work)

        def browse(e):
            image_assets.choose_file(self.app, strings.t("sx_attach"), list(business_rules.EXTENSIONS), add,
                                     on_error=lambda: self.app._toast(strings.t("file_picker_unavailable")))
        draw()
        return _box(ft.Column([
            _text(strings.t("sx_rules"), color=T.INK, bold=True), _text(strings.t("sx_rules_note"), 11.5), chips,
            ft.Row([ghost_btn(strings.t("sx_attach"), icon=ft.Icons.ATTACH_FILE, on_click=browse),
                    _text(strings.t("sx_attach_kinds"), 11.5)], spacing=8), said], spacing=8, tight=True))

    @staticmethod
    def _cannot_read(exc):
        return strings.t("sx_doc_" + exc.why, name=exc.name)

    # ── where to look ─────────────────────────────────────────────────────
    def _setup(self, e=None, problem="", note=""):
        app = self.app
        site = _field(strings.t("auto_lbl_site_url"), app.auto_site_url, hint_text="https://test.example.com")
        login = _field(strings.t("sx_login_url"), app.auto_login_url)
        user = _field(strings.t("auto_lbl_test_user"), app.auto_login_user, expand=True)
        password = _field(strings.t("auto_lbl_test_pass"), app.auto_login_pass, password=True, can_reveal_password=True, expand=True)

        code = _field(strings.t("auto_lbl_otp_secret"), getattr(app, "auto_otp_secret", ""), password=True, can_reveal_password=True)

        def keep(label, attr, hint, secret):
            return _field(label, getattr(app, attr, ""), hint_text=hint, password=secret, can_reveal_password=secret,
                          on_change=lambda e: setattr(app, attr, e.control.value or ""))
        messages = auto_wizard.fold(app, "sx_mail", "mc_title", ft.Icons.MARK_EMAIL_UNREAD_OUTLINED,
                                    lambda: any(sign_in_code.settings(app).values()), sign_in_code_ui.message_fields(app, keep))

        def pick(e):
            self.limit = int(e.control.value or 25)

        def allow(e):
            self.forms = bool(e.control.value)
        pages = _dropdown(str(self.limit), [(str(n), strings.t("sx_pages_n", n=n)) for n in LIMITS], pick, 200)
        forms = ft.Checkbox(value=self.forms, label=strings.t("sx_forms"), active_color=T.VIOLET, on_change=allow)

        def start(e):
            if self.running:
                return
            app.auto_site_url, app.auto_login_url = (site.value or "").strip(), (login.value or "").strip()
            app.auto_login_user, app.auto_login_pass = (user.value or "").strip(), password.value or ""
            if not app.auto_site_url:
                site.error = strings.t("sx_need_site")
                _refresh(site)
                return
            if app.auto_login_user and not app.auto_login_pass:
                password.error = strings.t("sx_need_password")
                _refresh(password)
                return
            pasted = (code.value or "").strip()
            if pasted and not sign_in_code.clean_secret(pasted):
                code.error = strings.t("sx_bad_secret")
                _refresh(code)
                return
            app.auto_otp_secret = sign_in_code.clean_secret(pasted)
            if not app._apply_saved_ai_creds():
                self._setup(problem=strings.t("sx_need_ai"))
                return
            app._save_git_creds()
            self.picked_stories, self.read_docs = self._stories(), list(self.documents)
            self.running, self.stopping, self.claude = True, False, claude_run.on(app)
            self._progress()
            app._bg(self._work)
        self._put(strings.t("sx_title"),
                  _text(strings.t("sx_intro")),
                  *([_box(_text(problem, color=T.INK), T.RED_SOFT, T.RED)] if problem else []),
                  *([_box(_text(note, color=T.INK))] if note else []),
                  ft.Container(site, padding=ft.Padding.only(top=4)), login, ft.Row([user, password], spacing=12), code,
                  _text(strings.t("sx_login_note"), 11.5), messages,
                  self._rules_box(),
                  ft.Row([pages], spacing=12), forms,
                  *([_text(strings.t("cg_setup"), 11.5)] if claude_run.on(app) else []),
                  ft.Row([primary_btn(strings.t("sx_start"), icon=ft.Icons.TRAVEL_EXPLORE, on_click=start)],
                         spacing=8, alignment=ft.MainAxisAlignment.END))

    # ── the run ───────────────────────────────────────────────────────────
    def _progress(self, now=""):
        self.now = _text(now or strings.t("sx_opening"), color=T.INK)
        stop = ghost_btn(strings.t("sx_stop"), icon=ft.Icons.STOP_CIRCLE_OUTLINED, on_click=lambda e: halt())

        def halt():
            self.stopping = True
            self.now.value = strings.t("sx_stopping")
            _refresh(self.now)
        self._put(strings.t("sx_title"), *([self._send_box()] if self.claude else []),
                  self.now, ft.ProgressBar(color=T.VIOLET, bgcolor=T.VIOLET_SOFT),
                  ft.Row([stop], alignment=ft.MainAxisAlignment.END))

    def _send_box(self):
        """Claude's app can't be started from here: the user sends it one message."""
        return _box(claude_message(self.app))

    def _say(self, text):
        if not self.stopping:
            self.now.value = text
            self.app.ui_safe(lambda: _refresh(self.now))

    def _file(self):
        return (self.app.auto_test_case_file or "") if backend_setup.automation_uses_file_source(self.app) else ""

    def _other_file(self):
        """The result speaks of a file that is no longer the selected one."""
        return bool(self.compared) and self.compared != self._file()

    def _work(self):
        app, problem, found, begun = self.app, "", None, claude_run.begin(self.app)

        def step(kind, n, more):
            self._say(strings.t("sx_page", n=n, limit=self.limit, path=str(more)[:70]) if kind == "page"
                      else strings.t("sx_code_typing") if kind == "code"
                      else strings.t("sx_code_waiting") if kind == "mail"
                      else strings.t("sx_writing", n=n, total=more))

        def ask(prompt):
            if begun and claude_run.on(app):
                doing = self.now.value
                self._say(strings.t("sx_claude_wait"))
                try:
                    return app._claude_route.ask(prompt, "site_explore", stopped=lambda: self.stopping, on_seen=lambda: self._say(doing))
                except E.StopRequested:
                    return "{}"                 # what is written so far stays
                finally:
                    self._say(doing)
            return E.ai_complete(prompt, max_tokens=8000, want_json=True, usage_tag="site_explore", on_retry=lambda m: self._say(str(m)))
        try:
            login = {"url": app.auto_login_url, "user": app.auto_login_user, "password": app.auto_login_pass,
                     "otp_secret": app.auto_otp_secret or E.read_env_value(app._auto_project_dir(), "OTP_SECRET"),
                     **sign_in_code.settings(app, app._auto_project_dir())}
            stopped = lambda: self.stopping     # noqa: E731
            # As picked now: E.OUTPUT_LANG follows only when a run starts.
            language = E.LANGUAGES.get(getattr(app, "run_lang", ""), {}).get("name") or E.out_lang_name()
            rules, existing = {"rules": [], "look_for": [], "cut": False}, []
            compared = self._file()
            saved = X.cases_of(compared)
            if self.picked_stories or self.read_docs:
                self._say(strings.t("sx_reading"))
                texts = business_rules.read_stories(app, self.picked_stories) if self.picked_stories else []
                existing += business_rules.existing_titles(app, self.picked_stories) if self.picked_stories else []
                rules = business_rules.find_rules(texts + self.read_docs, ask, hide=(app.auto_login_user, app.auto_login_pass) + tuple(
                                                      login[k] for k in ("otp_secret", "mail_user", "mail_pass") if login[k]),
                                                  should_stop=stopped)
            if self.stopping:
                raise _Stopped
            site = X.explore(app.auto_site_url, login, self.limit, cb=lambda *a, **k: step(*a) if len(a) == 3 else None,
                             should_stop=stopped, look_for=rules["look_for"])
            if not site["pages"]:
                raise X.CannotExplore(strings.t("sx_no_pages"))
            cases = X.write_cases(site["pages"], ask, existing=existing, forms=self.forms,
                                  language=language, should_stop=stopped, cb=step, rules=rules["rules"], saved=saved,
                                  signed_in=bool(app.auto_login_user))
            if self.stopping and not cases["cases"]:
                raise _Stopped
            self.found = found = dict(site, rules=len(rules["rules"]), cut=rules["cut"], stopped=self.stopping,
                              asked=bool(self.picked_stories or self.read_docs), **cases)
            self.picked, self.compared = [not c["check"] for c in cases["cases"]], compared if saved else ""
        except business_rules.CannotRead as exc:
            problem = self._cannot_read(exc)
        except Exception as exc:
            problem = (strings.t("sx_" + exc.why, err=getattr(exc, "more", "")) if getattr(exc, "why", "") else
                       strings.t("sx_failed", err=str(exc)[:300] or type(exc).__name__))
        halted = self.stopping and not found            # also when stopping is what made it fail
        if halted:
            problem = ""
        if begun:
            claude_run.finish(app, "The user stopped it in QA Studio before there was a test case. Nothing else to do." if halted else
                              "It stopped. %s" % problem if problem else "QA Studio has %d test cases. They aren't saved yet: "
                              "the user reviews them in QA Studio and chooses what to keep." % len(self.found["cases"]))
        self.running = False
        app.ui_safe(lambda: self._setup(problem=problem, note=strings.t("sx_stopped") if halted else "") if problem or halted else self._results())

    # ── the cases ─────────────────────────────────────────────────────────
    def _results(self, e=None):
        found, cases = self.found, self.found["cases"]
        notes = [strings.t("sx_found", pages=len(found["pages"]), cases=len(cases))]
        if found["stopped"]:
            notes.append(strings.t("sx_stopped"))
        other = self.said_other = self._other_file()
        if other:
            notes.append(strings.t("sx_other_file", file=os.path.basename(self.compared)))
        if found["rules"] and not other:
            notes.append(strings.t("sx_covered", n=found["rules"] - len(found["uncovered"]), total=found["rules"]))
        if found["in_file"] and not other:
            notes.append(strings.t("sx_in_file", n=found["in_file"]))
        if found["repeated"]:
            notes.append(strings.t("sx_repeated", n=found["repeated"]))
        if found["dropped"]:
            notes.append(strings.t("sx_dropped", n=found["dropped"]))
        if found["timed_out"]:
            notes.append(strings.t("sx_time"))
        warn = [strings.t("sx_failed", err=found["error"][:300])] if found["error"] else []
        warn += [strings.t("sx_broken", url=b["url"], status=b["status"], page=b["from"]) for b in found["broken"][:5]]
        if found["asked"] and not found["rules"]:
            warn.append(strings.t("sx_no_rules"))
        if found["cut"]:
            warn.append(strings.t("sx_rules_cut"))
        rows = [self._row(i, c) for i, c in enumerate(cases)]
        if found["uncovered"]:
            left = [t for r in found["uncovered"] for t in (
                _text("• " + ("%s: %s" % (r["from"], r["rule"])).lstrip(": "), 12, rtl=E._starts_rtl(r["rule"]) or None), _text(_why(r), 12))]
            if any(r["why"] == "form" for r in found["uncovered"]):
                left.append(ft.Row([ghost_btn(strings.t("sx_with_forms"), icon=ft.Icons.REFRESH, on_click=self._with_forms)]))
            rows.append(_box(ft.Column([
                _text(strings.t("sx_uncovered", n=len(found["uncovered"])), 12.5, T.INK, True), *left], spacing=4, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)))
        if found["misfits"]:
            rows.append(_box(ft.Column([_text(strings.t("sx_misfits"), 12.5, T.INK, True)] + [
                t for m in found["misfits"][:5] for t in (_text("• " + m["title"], 12), _text(_why(m), 12))], spacing=4, tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH)))
        self.keep = _text("", 12)
        self._count()
        app = self.app
        actions = [ghost_btn(strings.t("sx_again"), icon=ft.Icons.REFRESH, on_click=self._setup), ft.Container(expand=True)]
        if cases:
            if backend_setup.tracker_available(app) and not app.readonly:
                actions.append(ghost_btn(strings.t("sx_to_tracker", where=backend_setup.case_store_label(app)),
                                         icon=ft.Icons.CLOUD_UPLOAD_OUTLINED, on_click=self._tracker))
            actions.append(primary_btn(strings.t("sx_to_file"), icon=ft.Icons.SAVE_ALT, on_click=self._to_file))
        if cases and self._same_file():
            notes.append(strings.t("sx_add", file=os.path.basename(self.app.auto_test_case_file)))
        self._put(strings.t("sx_results"), _text(" ".join(notes), color=T.INK),
                  *([_box(ft.Column([_text(w, color=T.INK) for w in warn], spacing=4, tight=True), T.AMBER_SOFT, T.AMBER)] if warn else []),
                  ft.Column(rows, spacing=8, height=360 if len(rows) > 3 or len(found["uncovered"]) > 5 else None,
                            scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                  self.keep, ft.Row(actions, spacing=8))

    def _with_forms(self, e=None):
        """Back to the start with the option ticked; the user still presses Start."""
        self.forms = True
        self._setup()

    def _count(self):
        self.keep.value = strings.t("sx_keep", n=sum(self.picked), total=len(self.picked)) if self.picked else ""

    def _row(self, i, case):
        def tick(e):
            self.picked[i] = bool(e.control.value)
            self._count()
            _refresh(self.keep)
        steps = [_text("%d. %s" % (n, s["action"]) + ("\n%s: %s" % (strings.t("ft_f_expected"), s["expected"]) if s["expected"] else ""),
                       12, selectable=True, rtl=E._starts_rtl(s["action"])) for n, s in enumerate(case["steps"], 1)]
        return _box(ft.Column([
            ft.Row([ft.Checkbox(value=self.picked[i], active_color=T.VIOLET, on_change=tick),
                    _text(case["title"], 13, T.INK, True, expand=True)], spacing=4),
            *([_text(strings.t("sx_rule", rule="\u2068%s\u2069" % case["rule"] if strings.ui_is_rtl() else case["rule"]), 11.5, T.VIOLET_INK,
                     rtl=E._starts_rtl(case["rule"].partition(": ")[2]) or None)] if case.get("rule") else []),
            *([_text(strings.t("sx_check"), 11.5, T.AMBER)] if case["check"] else []), *steps], spacing=4, tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH))

    def _chosen(self):
        chosen = [c for c, keep in zip(self.found["cases"], self.picked) if keep]
        if not chosen:
            self.app._toast(strings.t("sx_none_picked"))
        return chosen

    def _same_file(self):
        """The selected file holds cases for these rules: the new ones go in it.
        In a file of their own they would leave the others out of the next run."""
        return (self.found["add"] and not self._other_file() and backend_setup.automation_uses_file_source(self.app)
                and X.can_add(self.app.auto_test_case_file))

    def _to_file(self, e=None):
        chosen, app = self._chosen(), self.app
        if not chosen:
            return
        folder = app._auto_project_dir() or os.path.join(os.path.expanduser("~"), "Downloads")
        try:
            path = X.add_to(app.auto_test_case_file, chosen) if self._same_file() else X.save(folder, chosen)
        except OSError as exc:
            app._toast(strings.t("sx_failed", err=exc))
            return
        app._close_dialog()
        app.auto_source_mode = "file"           # also when it was started from the tracker's stories
        app._set_auto_test_case_file(path)
        app._toast(strings.t("sx_saved", n=len(chosen), file=path))

    # ── the tracker ───────────────────────────────────────────────────────
    def _tracker(self, e=None):
        chosen, app = self._chosen(), self.app
        if not chosen:
            return
        where = backend_setup.case_store_label(app)
        at = {"plan": None, "story": None, "busy": False}
        said = ft.Column([], spacing=4, tight=True)
        plans = _dropdown(None, [], lambda e: pick_plan(e.control.value), 720)
        stories = _dropdown(None, [], lambda e: pick_story(e.control.value), 720)
        plans.label, stories.label = strings.t("sx_plan"), strings.t("sx_story")
        actions = ft.Row([], spacing=8, alignment=ft.MainAxisAlignment.END)

        def draw(*rows):
            stories.disabled = at["busy"] or at["plan"] is None
            plans.disabled = at["busy"]
            said.controls = list(rows)
            actions.controls = [ghost_btn(strings.t("ft_back"), on_click=self._results, disabled=at["busy"]),
                                green_btn(strings.t("sx_write_n", n=len(chosen)), icon=ft.Icons.CLOUD_UPLOAD_OUTLINED,
                                          disabled=at["busy"] or at["story"] is None, on_click=write)]
            app.ui_safe(lambda: _refresh(plans, stories, said, actions))

        def bad(exc):
            return _box(_text(strings.t("sx_failed", err=str(exc)[:300] or type(exc).__name__), color=T.INK), T.RED_SOFT, T.RED)

        def fill(box, rows):
            box.options = [ft.DropdownOption(key=str(r["id"]), text="[%s] %s" % (r["id"], r.get("name") or r.get("title") or "")) for r in rows]

        def load_plans():
            try:
                rows = app._plans or backend_setup.fetch_plans(app, app.project)
                fill(plans, rows)
                # One story explored: that is where its cases belong. Shown, and the user still presses.
                one = self.picked_stories[0] if len(self.picked_stories) == 1 else {}
                if one.get("plan_id") and any(str(r["id"]) == str(one["plan_id"]) for r in rows):
                    plans.value = str(one["plan_id"])
                    pick_plan(plans.value, str(one["id"]))
                else:
                    draw()
            except Exception as exc:
                draw(bad(exc))

        def pick_plan(value, wanted=None):
            at.update(plan=value, story=None)
            stories.value, stories.options = None, []
            draw(_text(strings.t("sx_loading")))

            def work():
                try:
                    rows, problem = backend_setup.fetch_stories_for_plan(app, _id(value)), None
                except Exception as exc:
                    rows, problem = [], bad(exc)
                if at["plan"] == value:                 # another plan was picked meanwhile
                    fill(stories, rows)
                    if any(str(r["id"]) == wanted for r in rows):
                        stories.value = at["story"] = wanted
                    draw(*([problem] if problem else [] if rows else [_text(strings.t("sx_no_stories"))]))
            app._bg(work)

        def pick_story(value):
            at["story"] = value
            draw()

        def write(e):
            if at["busy"]:
                return
            at["busy"] = True
            draw(_text(strings.t("sx_saving", where=where)))

            def work():
                try:
                    out = X.save_to_tracker(backend_setup.generation_ops(app), app.project, _id(at["plan"]), _id(at["story"]), chosen)
                except Exception as exc:
                    at["busy"] = False
                    draw(bad(exc))
                    return
                rows = [_box(_text(strings.t("sx_written", n=len(out["created"]), where=where, keys=", ".join(out["created"][:20])),
                                   color=T.INK), T.GREEN_SOFT, T.GREEN)] if out["created"] else []
                if out["existed"]:
                    rows.append(_text(strings.t("sx_existed", n=out["existed"])))
                rows += [bad("%s: %s" % f) for f in out["failed"][:3]]
                at.update(busy=False, story=None)       # a second press can't write them twice
                stories.value = None
                draw(*rows)
            app._bg(work)
        self._put(strings.t("sx_to_tracker", where=where), _text(strings.t("sx_tracker_note", n=len(chosen), where=where)),
                  plans, stories, said, actions)
        draw(_text(strings.t("sx_loading")))
        app._bg(load_plans)


def _id(value):
    """Azure and TestRail use numbers, Jira uses keys."""
    return int(value) if str(value).isdigit() else value
