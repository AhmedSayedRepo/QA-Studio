"""QA Studio's end of claude_chat.py: asks the user before anything that Claude
wants to start from a chat, does it the way the app's own buttons do, and tells
the chat how it goes. What is saved in a tracker is asked every single time."""
import os
import threading
import time
from types import SimpleNamespace

import flet as ft

import auth_supabase as auth
import auto_wizard
import automation
import automation_ai_source
import backend_setup
import claude_chat
import claude_run
import claude_writer
import engine as E
import failed_tests
import failures_ui
import sign_in_code
import site_explorer
import strings
import theme as T
from failures_ui import _box, _dropdown, _refresh, _text
from ui import ghost_btn, green_btn

EVERY = 1               # seconds between looks for a request
MAX_TITLE, MAX_TEXT, MAX_STEPS = 500, 5000, 60


class Cannot(Exception):
    """A reason for Claude to pass on."""


def _words(exc):
    full = getattr(exc, "full_message", None)
    return ((full() if callable(full) else str(exc)) or type(exc).__name__)[:500]


def _id(value):
    """Azure and TestRail use numbers, Jira uses keys."""
    return int(value) if str(value).isdigit() else value


class Desk:
    def __init__(self, app):
        self.app, self.job, self.draft = app, None, None
        self.dialog, self.over = None, threading.Event()

    def start(self, every=EVERY):
        claude_chat.forget()

        def look():
            while not self.over.wait(every):
                try:
                    self.look()
                except Exception as exc:        # noqa: BLE001 - the next request still counts
                    import diag_log
                    diag_log.log("claude_chat", exc)
        threading.Thread(target=look, daemon=True).start()

    def quit(self):
        self.over.set()

    def look(self):
        if auth.configured() and not getattr(self.app, "user", None):
            return
        asked = claude_chat.request()
        if not asked:
            return
        if asked.get("kind") == "stop":
            if self.job and self.job.id == asked["data"].get("id"):
                self.job.cancel()
            return
        do = {"run_tests": self._run_tests, "generate_cases": self._generate_cases, "save_cases": self._save_cases,
              "create_bug": self._create_bug}.get(asked.get("kind"))
        if do:
            self.job = job = claude_chat.Job(asked)
            job.cancel = lambda: self._refuse(job, "stopped", "The user's request was taken back before it started.")
            threading.Thread(target=self._guarded, args=(job, do, asked["data"]), daemon=True).start()

    def _guarded(self, job, do, *args):
        try:
            do(job, *args)
        except Cannot as exc:
            job.end("failed", str(exc))
        except Exception as exc:                # noqa: BLE001 - tracker, network
            job.end("failed", "QA Studio couldn't do that: " + _words(exc))

    # ── before anything starts ────────────────────────────────────────────
    def _may(self, writes=False):
        app = self.app
        if not app.can(auth.CAP_RUN) or writes and getattr(app, "readonly", False):
            raise Cannot("This QA Studio account doesn't have permission for that.")

    def _free(self):
        app = self.app
        explorer = app.__dict__.get("_site_explorer")
        if any(getattr(app, k, False) for k in ("_auto_running", "_run_active", "_start_pending", "_reg_busy", "_cp_busy",
                                                "_cp_stories_loading", "_perf_running")) or explorer and explorer.running:
            raise Cannot("QA Studio is busy with something the user started there. Try again when it is done.")

    def _ask(self, job, title, rows, yes, do, width=520):
        """The question, over whatever screen is open. do() runs once, after the press.
        yes: the button's text, or a function that makes the button from its on_click."""
        def allow(e):
            if job.begin():
                self._close(job)
                threading.Thread(target=self._guarded, args=(job, lambda j: do()), daemon=True).start()

        button = yes(allow) if callable(yes) else green_btn(yes, on_click=allow, ignore_ro=True)
        self._show(job, ft.AlertDialog(
            modal=True, title=_text(title, 16, T.INK, True),
            content=ft.Container(ft.Column(rows, spacing=10, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                                 width=width),
            actions=[ghost_btn(strings.t("ch_no"), ignore_ro=True, on_click=lambda e: self._refuse(job)), button]))

    def _show(self, job, dialog):
        def show():
            if not job.over.is_set():
                self.dialog = dialog
                self.app._show_dialog(dialog)
                _to_front(self.app)
        self.app.ui_safe(show)

    def _close(self, job):
        """Only our own dialog: the user may have opened another one over it."""
        dialog, self.dialog = self.dialog, None
        if dialog is not None and getattr(self.app, "_dialog", None) is dialog:
            self.app._close_dialog()

    def _refuse(self, job, state="refused", message="The user didn't allow it. Don't ask again unless they say so."):
        if job.end(state, message):
            self._close(job)

    # ── a run in the app: the Automation screen shows it ──────────────────
    def _work(self, job, label, work):
        """work(log) as a run of the Automation screen, with its Stop button."""
        app = self.app
        self._free()                            # the user may have started something meanwhile
        job.cancel = app._stop_automation
        app._save_git_creds()
        app._auto_running, app._auto_stop, app._auto_paused = True, False, False
        E.clear_stop()
        app._auto_log = []
        app._reset_auto_retry_state()
        app._auto_log_toggles, app._auto_result = {}, None
        st = auto_wizard.state(app)
        auto_wizard._cancel(st)
        was_open = st["show_log"]
        st.update(writing=label, show_log=True)
        app.ui_safe(lambda: automation.refresh_run_ui(app, starting=True))
        app._toast(strings.t("ch_started"))

        def log(msg, tone="dim"):
            app._auto_logmsg(msg, tone)
        try:
            work(log)
        except E.StopRequested:
            job.end("stopped", "It was stopped.")
        except Exception as exc:
            log(_words(exc), "err")
            raise
        finally:
            app._auto_running = app._auto_stop = False
            st.update(writing=False, show_log=was_open)
            app.ui_safe(lambda: automation.refresh_run_ui(app))

    def _run_tests(self, job, data):
        app = self.app
        self._may()
        self._free()
        folder = app._auto_project_dir()
        target = E._ci_target(folder, failed_tests.target_of(folder)) if folder else ""
        if not target:
            raise Cannot("There are no generated tests in the project folder open in QA Studio. They are made with Generate on its "
                         "Automation screen.")

        def work(log):
            done = []

            def cb(msg, tone="dim"):
                if str(msg).strip()[:1] in "✓✘√×" and str(msg).strip():
                    done.append(msg)
                    job.working("%d tests finished" % len(done))
                log(msg, tone)
            out = E.run_project_tests(folder, target, cb=cb, should_stop=lambda: app._auto_stop,
                                      # Claude explains the failures in the chat anyway.
                                      ai_triage=bool(getattr(app, "auto_ai_triage", False)) and not claude_run.on(app),
                                      open_report=False)        # the user is in the chat, which has the result
            if app._auto_stop:
                job.end("stopped", "The run was stopped, so it has no result.")
            elif not out["ran"]:
                raise Cannot("The tests couldn't be started. The Activity log in QA Studio says why.")
            elif out["results"] is None:
                job.end("done", "The run ended with exit code %s, but the project wrote no results. Ask the user to look at the "
                        "Activity log in QA Studio." % out["code"])
            else:
                job.end("done", "The run is over.", {"ran": True})
        self._ask(job, strings.t("ch_title"), [
            _text(strings.t("ch_run"), color=T.INK), _box(_text("%s\n%s" % (folder, target.capitalize()), 12, T.INK, rtl=False)),
            _text(strings.t("ch_run_note"), 12)], strings.t("ch_run_yes"), lambda: self._work(job, "ch_running", work))

    # ── test cases ────────────────────────────────────────────────────────
    def _view(self, project=""):
        """The app as backend_setup sees it, for one project, without changing what the user has open."""
        app = self.app
        project = project or app.project or app.creds.get("last_project_" + backend_setup.active(app.creds)) or ""
        if not project:
            raise Cannot("No project was used yet. Ask the user to choose one in QA Studio's Setup.")
        return SimpleNamespace(creds=app.creds, project=project, connected=app.connected, readonly=app.readonly,
                               _plans=getattr(app, "_plans", None) if project == app.project else None)

    def _plan(self, view):
        """The test plan picked in Setup, when it is of this project."""
        return getattr(self.app, "plan_id", None) if view.project == self.app.project else None

    def _ops(self, view):
        ops = backend_setup.generation_ops(view) or E._default_ops()
        ops.connect(view.project)
        return ops

    def _generate_cases(self, job, data):
        app = self.app
        self._may()
        self._free()
        if not app.connected and not app._apply_saved_ai_creds():
            raise Cannot("QA Studio has no AI to ask. The user can save an API key in Setup, or choose Claude in Settings.")
        view = self._view(data.get("project") or "")
        ops = self._ops(view)
        wanted = list(dict.fromkeys(data["story_ids"]))
        stories = ops.fetch_stories([_id(s) for s in wanted])
        if len(stories) < len(wanted):
            found = {str(s.id).casefold() for s in stories}
            raise Cannot("Not found in %s: %s. Use the ids from list_stories." % (
                view.project, ", ".join(w for w in wanted if w.casefold() not in found) or "some of the stories"))

        def work(log):
            claude = claude_run.on(app)
            E.set_output_lang(getattr(app, "run_lang", app.lang))
            plan, out = self._plan(view), []
            job.working("0 of %d stories" % len(stories), asks=claude)
            failed = None
            try:
                for n, story in enumerate(stories):
                    title = story.fields.get("System.Title", "")
                    criteria = E._resolve_ac_links(story.fields.get("Microsoft.VSTS.Common.AcceptanceCriteria", ""), view.project)
                    cases = automation_ai_source.generate_story_cases(
                        E, story.id, title, criteria, log=log, should_stop=lambda: app._auto_stop,
                        existing=self._existing(ops, view, plan, story.id), style=getattr(app, "case_style", "manual"), fold=False)
                    if app._auto_stop:
                        break
                    out.append({"id": str(story.id), "title": title, "cases": cases})
                    job.working("%d of %d stories" % (n + 1, len(stories)))
            except E.StopRequested:
                pass
            except Exception as exc:            # noqa: BLE001 - what is written so far is kept
                failed = E.classify_ai_error(exc)[1]
                log(failed, "err")
            number, flat = 0, []
            for story in out:
                for i, case in enumerate(story["cases"]):
                    number += 1
                    story["cases"][i] = {"number": number, "title": case["title"], "steps": [_step(s) for s in case["steps"]]}
                    flat.append(dict(story["cases"][i], story_id=story["id"], story_title=story["title"]))
            result = {"project": view.project, "stories": out} if flat else None
            if flat:
                self.draft = {"path": job.path, "project": view.project, "cases": flat}
            kept = " The cases written before that are in the draft." if flat else ""
            if app._auto_stop:
                job.end("stopped", "It was stopped." + kept, result)
            elif failed:
                job.end("failed", failed + kept, result)
            else:
                job.end("done", "A draft: nothing is saved. Show it to the user. save_cases saves what they choose."
                        if flat else "The AI found no new test cases for these stories.", result)

        def start():
            self._work(job, "ch_writing", lambda log: claude_run.around(
                app, lambda: work(log), lambda: "The test cases are written. Call check_work for them.", chat=True)())
        self._ask(job, strings.t("ch_title"), [
            _text(strings.t("ch_gen"), color=T.INK),
            _box(ft.Column([_text("[%s] %s" % (s.id, s.fields.get("System.Title", "")), color=T.INK) for s in stories], spacing=4, tight=True)),
            _text(strings.t("ch_gen_claude" if claude_run.on(app) else "ch_gen_key"), 12)], strings.t("ch_gen_yes"), start)

    def _existing(self, ops, view, plan, story_id):
        """The titles this story has in the plan picked in Setup, so they aren't written again."""
        if not plan:
            return []
        try:
            suite = ops.discover_suites(view.project, plan, [story_id], create_missing=False).get(story_id)
            return [t.get("title") or "" for t in ops.existing_titles(view.project, plan, suite)] if suite else []
        except Exception:                       # noqa: BLE001 - saving looks again
            return []

    def _chosen(self, wanted):
        draft = self.draft if self.draft and self.draft["path"] == claude_writer._path("work") else {"project": "", "cases": []}
        known, cases = {c["number"]: c for c in draft["cases"]}, []
        if not draft["cases"] and (not wanted or any(isinstance(w, dict) and "number" in w for w in wanted)):
            raise Cannot("There is no draft in QA Studio anymore. Call generate_cases again, or pass whole cases.")
        for n, want in enumerate(wanted or [{"number": k} for k in known], 1):
            if not isinstance(want, dict) or set(want) - {"number", "story_id", "title", "steps"}:
                raise Cannot("Case %d isn't as described: number, story_id, title, steps." % n)
            if "number" in want and want["number"] not in known:
                raise Cannot("The draft has no case %s." % want["number"])
            case = dict(known.get(want.get("number"), {"story_id": "", "story_title": "", "title": "", "steps": []}), **want)
            steps = [_step(s) for s in case["steps"] if isinstance(s, dict)] if isinstance(case["steps"], list) else []
            case.update(title=str(case["title"]).strip(), story_id=str(case["story_id"]).strip(),
                        steps=[s for s in steps if s["action"] or s["expected"]])
            if not (case["title"] and case["story_id"] and case["steps"]):
                raise Cannot("Case %d needs a story_id, a title and steps." % n)
            if len(case["title"]) > MAX_TITLE or len(case["steps"]) > MAX_STEPS or any(len(v) > MAX_TEXT for s in case["steps"] for v in s.values()):
                raise Cannot("Case %d is too long." % n)
            cases.append(case)
        return draft["project"], cases

    def _save_cases(self, job, data):
        app = self.app
        self._may(writes=True)
        self._free()
        project, cases = self._chosen(data["cases"])
        view = self._view(project)
        where = backend_setup.case_store_label(app)
        plans = _dropdown(None, [], lambda e: pick(e.control.value), None)
        plans.label = strings.t("sx_plan")
        said = ft.Column([_text(strings.t("sx_loading"))], spacing=4, tight=True)
        yes, press = ft.Container(), []

        def draw():
            yes.content = green_btn(strings.t("ch_save_yes", n=len(cases), where=where), icon=ft.Icons.CLOUD_UPLOAD_OUTLINED,
                                    disabled=not plans.value, on_click=press[0], ignore_ro=True)

        def button(on_click):
            press.append(on_click)
            draw()
            return yes

        def pick(value):
            plans.value = value
            draw()
            app.ui_safe(lambda: _refresh(plans, yes))

        def save():
            self._free()
            job.cancel = lambda: None           # a half-written story helps nobody
            job.working("Saving in %s" % where)
            E.set_output_lang(getattr(app, "run_lang", app.lang))
            E.set_case_style(getattr(app, "case_style", "manual"))
            out = {"created": [], "already_there": 0, "failed": []}
            for story in dict.fromkeys(c["story_id"] for c in cases):
                mine = [c for c in cases if c["story_id"] == story]
                try:
                    got = site_explorer.save_to_tracker(backend_setup.generation_ops(view), view.project, _id(plans.value), _id(story), mine)
                except Exception as exc:        # noqa: BLE001 - the other stories go on
                    out["failed"] += ["%s: %s" % (c["title"], _words(exc)) for c in mine]
                    continue
                out["created"] += got["created"]
                out["already_there"] += got["existed"]
                out["failed"] += ["%s: %s" % f for f in got["failed"]]
            app._toast(strings.t("ch_saved", n=len(out["created"]), where=where))
            job.end("done" if out["created"] or not out["failed"] else "failed", "Saved %d of %d in %s." % (len(out["created"]), len(cases), where), out)

        self._ask(job, strings.t("ch_title"), [
            _text(strings.t("ch_save", n=len(cases), where=where), color=T.INK),
            ft.Column([self._case(c) for c in cases], spacing=8, height=300 if len(cases) > 1 or len(cases[0]["steps"]) > 3 else None,
                      scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            ft.Container(plans, padding=ft.Padding.only(top=6)), said], button, save, 680)
        try:
            rows = backend_setup.fetch_plans(view, view.project)
        except Exception as exc:                # noqa: BLE001
            said.controls = [_box(_text(strings.t("sx_failed", err=_words(exc)[:300]), color=T.INK), T.RED_SOFT, T.RED)]
        else:
            view._plans = rows              # their names: a hybrid finds its own plan by name
            plans.options = [ft.DropdownOption(key=str(r["id"]), text="[%s] %s" % (r["id"], r.get("name") or "")) for r in rows]
            said.controls = [] if rows else [_text(strings.t("ch_no_plan"), color=T.INK)]
            if any(str(r["id"]) == str(self._plan(view)) for r in rows):
                pick(str(self._plan(view)))
        app.ui_safe(lambda: _refresh(plans, said))

    def _case(self, case):
        lines, rtl = [], bool(E._starts_rtl(case["title"]))         # one side for the whole case
        for n, s in enumerate(case["steps"], 1):
            lines += [_text("%s: %s" % (strings.t("ch_before"), s["precondition"]), 12, rtl=rtl)] if s["precondition"] else []
            lines.append(_text("%d. %s" % (n, s["action"]), 12, T.INK, rtl=rtl))
            lines += [_text("%s: %s" % (strings.t("ft_f_expected"), s["expected"]), 12, rtl=rtl)] if s["expected"] else []
        story = "[%s] %s" % (case["story_id"], case["story_title"])
        return _box(ft.Column([_text(case["title"], 13, T.INK, True, rtl=rtl), _text(story.strip(), 11.5, rtl=rtl)] + lines, spacing=3, tight=True,
                              horizontal_alignment=ft.CrossAxisAlignment.STRETCH))

    # ── a bug ─────────────────────────────────────────────────────────────
    def _create_bug(self, job, data):
        app = self.app
        self._may(writes=True)
        if not app.project:
            raise Cannot("No project is open in QA Studio. Ask the user to connect in its Setup first.")
        if not backend_setup.can_file_bugs(app):
            raise Cannot("QA Studio can't file bugs in the connected tracker. Give the user the text instead.")
        folder, target = failures_ui._place(app)
        run, items = failed_tests.load(folder, target, list(sign_in_code.typed(app))) if target else (None, [])
        item = next((i for i in items if i["key"] == data["key"]), None)
        if not item:
            raise Cannot("The tests ran again meanwhile. Call get_run for the new numbers.")

        def closed(filed):
            if filed:
                job.end("done", "The bug is filed.", filed)
            else:
                self._refuse(job)
        review = failures_ui._Review(app, folder, run, items)
        before = review.filed.get(item["key"])
        if before:
            raise Cannot("The user already filed this one: %s %s" % (before["key"], before["url"]))
        def cancel():
            if item["key"] not in app.__dict__.get("_filing_bugs", ()):      # on its way to the tracker: it goes on
                self._refuse(job, "stopped", "The user's request was taken back before it was filed.")
        job.cancel = cancel
        self._show(job, review.from_chat(item, data["fields"], closed))


def _step(step):
    return {k: str(step.get(k) or "").strip() for k in ("precondition", "action", "expected")}


def _to_front(app):
    """The user is in Claude's app: bring the question before them."""
    window = getattr(app.page, "window", None)
    try:
        if window is not None:
            if window.minimized:
                window.minimized = False
                window.update()
            app.page.run_task(window.to_front)
    except Exception:                           # noqa: BLE001 - the chat tells them where to look
        pass
