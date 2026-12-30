"""The "Explore the site" dialog: where to look, what was found, and the test
cases to keep, as a file for the Automation screen or in the tracker."""
import os

import flet as ft

import backend_setup
import engine as E
import site_explorer as X
import strings
import theme as T
from failures_ui import _box, _dropdown, _refresh, _text
from ui import ghost_btn, green_btn, primary_btn

LIMITS = (10, 25, 50)


def open_explorer(app):
    """A run that is going, or its result, is still there when the dialog opens again."""
    seen = app.__dict__.get("_site_explorer") or _Explorer(app)
    app._site_explorer = seen
    if not seen.running and not seen.found:
        seen._setup()           # with what the Automation screen says now
    seen.show()


def _field(label, value, **kw):
    return ft.TextField(value=value or "", label=label, text_size=12.5, dense=True, filled=True, fill_color=T.CARD_2,
                        border_color=T.BORDER, focused_border_color=T.VIOLET, border_radius=T.R, **kw)


class _Explorer:
    def __init__(self, app):
        self.app = app
        self.title = _text("", 16, T.INK, True, expand=True)
        self.body = ft.Container(width=720)
        self.running = self.stopping = False
        self.limit, self.forms = 25, False
        self.found = None
        self._setup()

    def show(self):
        self.app._show_dialog(ft.AlertDialog(
            modal=True, content=self.body,
            title=ft.Row([ft.Icon(ft.Icons.TRAVEL_EXPLORE, size=20, color=T.VIOLET), self.title,
                          ft.IconButton(ft.Icons.CLOSE, icon_size=18, icon_color=T.INK_3, tooltip=strings.t("ft_close"),
                                        on_click=lambda e: self.app._close_dialog())], spacing=10)))

    def _put(self, title, *controls):
        self.title.value = title
        self.body.content = ft.Column(list(controls), spacing=12, tight=True,
                                      horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        _refresh(self.title, self.body)

    # ── where to look ─────────────────────────────────────────────────────
    def _setup(self, e=None, problem=""):
        app = self.app
        site = _field(strings.t("auto_lbl_site_url"), app.auto_site_url, hint_text="https://test.example.com")
        login = _field(strings.t("sx_login_url"), app.auto_login_url)
        user = _field(strings.t("auto_lbl_test_user"), app.auto_login_user, expand=True)
        password = _field(strings.t("auto_lbl_test_pass"), app.auto_login_pass, password=True, can_reveal_password=True, expand=True)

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
            if not app._apply_saved_ai_creds():
                self._setup(problem=strings.t("sx_need_ai"))
                return
            app._save_git_creds()
            self.running, self.stopping = True, False
            self._progress()
            app._bg(self._work)
        self._put(strings.t("sx_title"),
                  _text(strings.t("sx_intro")),
                  *([_box(_text(problem, color=T.INK), T.RED_SOFT, T.RED)] if problem else []),
                  ft.Container(site, padding=ft.Padding.only(top=4)), login, ft.Row([user, password], spacing=12),
                  _text(strings.t("sx_login_note"), 11.5),
                  ft.Row([pages], spacing=12), forms,
                  ft.Row([primary_btn(strings.t("sx_start"), icon=ft.Icons.TRAVEL_EXPLORE, on_click=start)],
                         alignment=ft.MainAxisAlignment.END))

    # ── the run ───────────────────────────────────────────────────────────
    def _progress(self):
        self.now = _text(strings.t("sx_opening"), color=T.INK)
        stop = ghost_btn(strings.t("sx_stop"), icon=ft.Icons.STOP_CIRCLE_OUTLINED, on_click=lambda e: halt())

        def halt():
            self.stopping = True
            self.now.value = strings.t("sx_stopping")
            _refresh(self.now)
        self._put(strings.t("sx_title"), self.now, ft.ProgressBar(color=T.VIOLET, bgcolor=T.VIOLET_SOFT),
                  ft.Row([stop], alignment=ft.MainAxisAlignment.END))

    def _say(self, text):
        if not self.stopping:
            self.now.value = text
            self.app.ui_safe(lambda: _refresh(self.now))

    def _work(self):
        app, problem = self.app, ""

        def step(kind, n, more):
            self._say(strings.t("sx_page", n=n, limit=self.limit, path=str(more)[:70]) if kind == "page"
                      else strings.t("sx_writing", n=n, total=more))

        def ask(prompt):
            return E.ai_complete(prompt, max_tokens=8000, want_json=True, usage_tag="site_explore", on_retry=lambda m: self._say(str(m)))
        try:
            login = {"url": app.auto_login_url, "user": app.auto_login_user, "password": app.auto_login_pass}
            site = X.explore(app.auto_site_url, login, self.limit, cb=lambda *a, **k: step(*a) if len(a) == 3 else None,
                             should_stop=lambda: self.stopping)
            if not site["pages"]:
                raise X.CannotExplore(strings.t("sx_no_pages"))
            cases = X.write_cases(site["pages"], ask, existing=X.titles_of(app.auto_test_case_file), forms=self.forms,
                                  language=E.out_lang_name(), should_stop=lambda: self.stopping, cb=step)
            self.found = dict(site, **cases)
            self.picked = [not c["check"] for c in cases["cases"]]
        except Exception as exc:
            problem = strings.t("sx_failed", err=str(exc)[:300] or type(exc).__name__)
        self.running = False
        app.ui_safe(lambda: self._setup(problem=problem) if problem else self._results())

    # ── the cases ─────────────────────────────────────────────────────────
    def _results(self, e=None):
        found, cases = self.found, self.found["cases"]
        notes = [strings.t("sx_found", pages=len(found["pages"]), cases=len(cases))]
        if found["repeated"]:
            notes.append(strings.t("sx_repeated", n=found["repeated"]))
        if found["dropped"]:
            notes.append(strings.t("sx_dropped", n=found["dropped"]))
        if found["timed_out"]:
            notes.append(strings.t("sx_time"))
        warn = [strings.t("sx_failed", err=found["error"][:300])] if found["error"] else []
        warn += [strings.t("sx_broken", url=b["url"], status=b["status"], page=b["from"]) for b in found["broken"][:5]]
        self.keep = _text("", 12)
        self._count()
        app = self.app
        actions = [ghost_btn(strings.t("sx_again"), icon=ft.Icons.REFRESH, on_click=self._setup), ft.Container(expand=True)]
        if cases:
            if backend_setup.tracker_available(app) and not app.readonly:
                actions.append(ghost_btn(strings.t("sx_to_tracker", where=backend_setup.case_store_label(app)),
                                         icon=ft.Icons.CLOUD_UPLOAD_OUTLINED, on_click=self._tracker))
            actions.append(primary_btn(strings.t("sx_to_file"), icon=ft.Icons.SAVE_ALT, on_click=self._to_file))
        self._put(strings.t("sx_results"), _text(" ".join(notes), color=T.INK),
                  *([_box(ft.Column([_text(w, color=T.INK) for w in warn], spacing=4, tight=True), T.AMBER_SOFT, T.AMBER)] if warn else []),
                  ft.Column([self._row(i, c) for i, c in enumerate(cases)], spacing=8, height=360 if len(cases) > 3 else None,
                            scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                  self.keep, ft.Row(actions, spacing=8))

    def _count(self):
        self.keep.value = strings.t("sx_keep", n=sum(self.picked), total=len(self.picked)) if self.picked else ""

    def _row(self, i, case):
        def tick(e):
            self.picked[i] = bool(e.control.value)
            self._count()
            _refresh(self.keep)
        steps = [_text("%d. %s" % (n, s["action"]) + ("\n%s: %s" % (strings.t("ft_f_expected"), s["expected"]) if s["expected"] else ""),
                       12, selectable=True) for n, s in enumerate(case["steps"], 1)]
        return _box(ft.Column([
            ft.Row([ft.Checkbox(value=self.picked[i], active_color=T.VIOLET, on_change=tick),
                    _text(case["title"], 13, T.INK, True, expand=True)], spacing=4),
            *([_text(strings.t("sx_check"), 11.5, T.AMBER)] if case["check"] else []), *steps], spacing=4, tight=True))

    def _chosen(self):
        chosen = [c for c, keep in zip(self.found["cases"], self.picked) if keep]
        if not chosen:
            self.app._toast(strings.t("sx_none_picked"))
        return chosen

    def _to_file(self, e=None):
        chosen, app = self._chosen(), self.app
        if not chosen:
            return
        folder = app._auto_project_dir() or os.path.join(os.path.expanduser("~"), "Downloads")
        try:
            path = X.save(folder, chosen)
        except OSError as exc:
            app._toast(strings.t("sx_failed", err=exc))
            return
        app._close_dialog()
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
                fill(plans, app._plans or backend_setup.fetch_plans(app, app.project))
                draw()
            except Exception as exc:
                draw(bad(exc))

        def pick_plan(value):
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
