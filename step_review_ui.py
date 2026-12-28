"""Dialogs for step_review.py. Each ``ask_*`` is called from the Automation
worker thread and blocks it until the user answers (or the run is stopped)."""
import os
import subprocess
import sys
import threading

import flet as ft

import automation_ai_source as ai_source
import strings
import step_review
import theme as T
from ui import ghost_btn, green_btn, primary_btn, danger_btn


def _wait(app, build, stopped):
    """Show ``build(answer)``'s dialog and block until answer() is called.
    Returns ``stopped`` if the run is stopped meanwhile."""
    done = threading.Event()
    box = {"value": stopped}

    def answer(value):
        if done.is_set():
            return
        box["value"] = value
        app._close_dialog()
        done.set()

    app.ui_safe(lambda: app._show_dialog(build(answer)))
    while not done.wait(0.3):
        if app._auto_stop:
            app.ui_safe(app._close_dialog)
            break
    return box["value"]


def open_file(path):
    """Open the CSV in the system's spreadsheet app."""
    try:
        if hasattr(os, "startfile"):
            os.startfile(path)  # noqa: S606 - the run's own output file
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
        return True
    except Exception:
        return False


def _title(icon, text):
    return ft.Row([
        ft.Container(ft.Icon(icon, size=18, color=T.VIOLET), width=34, height=34,
                     bgcolor=T.VIOLET_SOFT, border_radius=9, alignment=ft.Alignment.CENTER),
        ft.Text(text, size=16, weight=ft.FontWeight.W_800, color=T.INK, expand=True)],
        spacing=10)


def _note(text, color=None, bold=False):
    return ft.Text(text, size=12, color=color or T.INK_2,
                   weight=ft.FontWeight.BOLD if bold else ft.FontWeight.W_500)


def issue_text(item):
    """The reasons one case is flagged, in the UI language."""
    parts = [step_review.translate_issue(r, strings.t) for r in item["issues"]]
    if item["no_criteria"]:
        parts.insert(0, strings.t("sr_no_criteria"))
    return " · ".join(parts)


def ask_review(app, report, csv_path):
    """-> "ready" | "all" | "recheck" | ("edit", case id) | "stop"."""
    def build(answer):
        rows, seen = [], set()
        for sid, title in report["empty"]:
            rows.append(_note("%s · %s — %s" % (sid, title, strings.t("sr_no_cases")),
                              T.VIOLET_INK, True))
        for item in report["items"]:
            if item["story_id"] not in seen:
                seen.add(item["story_id"])
                rows.append(_note("%s · %s" % (item["story_id"], item["story_title"]),
                                  T.VIOLET_INK, True))
            rows.append(ft.Container(
                ft.Row([
                    ft.Column([ft.Text(item["case_title"], size=12.5, color=T.INK,
                                       weight=ft.FontWeight.BOLD),
                               _note(issue_text(item), T.VIOLET_INK)], spacing=3, expand=True),
                    _icon_btn(ft.Icons.EDIT_OUTLINED, strings.t("sr_edit_steps"),
                              lambda e, c=item["case_id"]: answer(("edit", c))),
                ], spacing=8),
                bgcolor=T.VIOLET_SOFT, border=ft.Border.all(1, T.VIOLET), border_radius=T.R_SM,
                padding=ft.Padding.symmetric(horizontal=10, vertical=8)))
        actions = [danger_btn(strings.t("sr_stop"), on_click=lambda e: answer("stop")),
                   ghost_btn(strings.t("sr_recheck"), on_click=lambda e: answer("recheck"))]
        if os.path.isfile(csv_path):
            actions.insert(1, ghost_btn(strings.t("sr_open_file"), icon=ft.Icons.TABLE_CHART_OUTLINED,
                                        on_click=lambda e: open_file(csv_path)))
        if report["total"]:
            actions.append(ghost_btn(strings.t("sr_all", n=report["total"]),
                                     on_click=lambda e: answer("all")))
        if report["ready"]:
            actions.append(green_btn(strings.t("sr_ready_only", n=report["ready"]),
                                     on_click=lambda e: answer("ready")))
        return ft.AlertDialog(
            modal=True,
            title=_title(ft.Icons.FACT_CHECK_OUTLINED, strings.t("sr_review_title")),
            content=ft.Container(width=640, content=ft.Column([
                _note(strings.t("sr_summary", ready=report["ready"],
                                bad=report["total"] - report["ready"]), T.INK, True),
                _note(strings.t("sr_review_hint")),
                ft.Column(rows, spacing=8, height=320, scroll=ft.ScrollMode.AUTO),
            ], spacing=10, tight=True)),
            actions=actions, actions_alignment=ft.MainAxisAlignment.END)

    return _wait(app, build, "stop")


def _icon_btn(icon, tooltip, on_click, disabled=False):
    return ft.IconButton(icon=icon, icon_size=17, icon_color=T.INK_3 if disabled else T.VIOLET_INK,
                         tooltip=tooltip, on_click=on_click, disabled=disabled)


def _field(value="", hint=None):
    return ft.TextField(value=value, hint_text=hint, text_size=12, multiline=True, min_lines=1,
                        max_lines=3, dense=True, border_color=T.BORDER,
                        focused_border_color=T.VIOLET, border_radius=T.R_SM)


def _ordered_rows(entries, draw):
    """A column of editable entries with move up / down / delete that redraws
    itself in place. ``draw(entry, number)`` returns the entry's controls."""
    column = ft.Column(spacing=8, tight=True)

    def redraw(update=True):
        rows = []
        for i, entry in enumerate(entries):
            def shift(e, index=i, by=0):
                step_review.move(entries, index, by)
                redraw()

            def remove(e, index=i):
                entries.pop(index)
                redraw()

            buttons = [_icon_btn(ft.Icons.ARROW_UPWARD, strings.t("sr_up"),
                                 lambda e, s=shift: s(e, by=-1), disabled=i == 0),
                       _icon_btn(ft.Icons.ARROW_DOWNWARD, strings.t("sr_down"),
                                 lambda e, s=shift: s(e, by=1), disabled=i == len(entries) - 1)]
            if not entry.get("blocked"):
                buttons.append(_icon_btn(ft.Icons.DELETE_OUTLINE, strings.t("sr_delete"), remove))
            new = entry.get("new")
            rows.append(ft.Container(
                ft.Row([ft.Text("%d" % (i + 1), size=12, color=T.INK_3, weight=ft.FontWeight.BOLD,
                                width=20),
                        ft.Column(draw(entry), spacing=4, expand=True, tight=True)]
                       + buttons, spacing=4),
                bgcolor=T.VIOLET_SOFT if new else T.CARD_2,
                border=ft.Border.all(1, T.VIOLET if new else T.BORDER), border_radius=T.R_SM,
                padding=ft.Padding.symmetric(horizontal=10, vertical=6)))
        column.controls = rows
        if update:
            column.update()

    redraw(update=False)
    return column, redraw


def ask_edit(app, case_title, steps):
    """Edit, add, delete and reorder one case's steps -> list of steps, or None."""
    entries = [{"action": _field(st.get("action", ""), strings.t("sr_action")),
                "expected": _field(st.get("expected", ""), strings.t("sr_expected"))}
               for st in steps]

    def build(answer):
        column, redraw = _ordered_rows(entries, lambda en: [en["action"], en["expected"]])

        def add(e):
            entries.append({"new": True, "action": _field(hint=strings.t("sr_action")),
                            "expected": _field(hint=strings.t("sr_expected"))})
            redraw()

        def save(e):
            answer([{"action": en["action"].value or "", "expected": en["expected"].value or ""}
                    for en in entries])

        return ft.AlertDialog(
            modal=True,
            title=_title(ft.Icons.EDIT_NOTE, case_title),
            content=ft.Container(width=640, content=ft.Column([
                ft.Column([column], height=340, scroll=ft.ScrollMode.AUTO),
                ghost_btn(strings.t("sr_add_step"), icon=ft.Icons.ADD, on_click=add),
            ], spacing=10, tight=True)),
            actions=[ghost_btn(strings.t("main_cancel"), on_click=lambda e: answer(None)),
                     primary_btn(strings.t("sr_save"), on_click=save)],
            actions_alignment=ft.MainAxisAlignment.END)

    return _wait(app, build, None)


def ask_missing(app, context, proposal):
    """A step the live page can't perform. -> {"choice": "apply" | "skip" |
    "continue" | "stop", "steps": confirmed order}. In the order, None is the
    blocked step, a str is a step the user wrote, a dict is a suggestion (with
    its value filled in)."""
    case, intent = context["case"], context["intent"]
    arabic = strings.UI_LANG == "ar"
    first = min(intent.get("from_steps") or [1])
    plain = step_review.plain_steps(case)
    before = [s["action"] for s in plain[:first - 1]]
    after = [s["action"] for s in plain[first:]]

    entries = []
    for st in proposal.get("steps") or []:
        value = None
        if st["verb"] != "click" and not st["value"]:
            value = _field(hint=strings.t("sr_value_hint"))
        entries.append({"new": True, "step": st, "value": value})
    keep = ft.Checkbox(value=not proposal.get("replaces"), active_color=T.VIOLET,
                       label=strings.t("sr_try_again"))
    entries.append({"blocked": True})

    def draw(entry):
        if entry.get("blocked"):
            return [ft.Text(intent.get("target", ""), size=12.5, color=T.INK,
                            weight=ft.FontWeight.BOLD), keep]
        if "own" in entry:
            return [entry["own"]]
        st = entry["step"]
        text = step_review.describe(st["verb"], st["label"], st["value"] or "…", arabic)
        return ([ft.Text(text, size=12.5, color=T.INK, weight=ft.FontWeight.BOLD),
                 _note(strings.t("sr_from_page"), T.VIOLET_INK)]
                + ([entry["value"]] if entry["value"] is not None else []))

    def build(answer):
        column, redraw = _ordered_rows(entries, draw)
        error = ft.Text("", size=11.5, color=T.RED, visible=False)

        def fail(key):
            error.value, error.visible = strings.t(key), True
            error.update()

        def add(e):
            at = next(i for i, en in enumerate(entries) if en.get("blocked"))
            entries.insert(at, {"new": True, "own": _field(hint=strings.t("sr_action"))})
            redraw()

        def apply(e):
            order = []
            for en in entries:
                if en.get("blocked"):
                    if keep.value:
                        order.append(None)
                elif "own" in en:
                    if (en["own"].value or "").strip():
                        order.append(en["own"].value.strip())
                else:
                    step = en["step"]
                    if en["value"] is not None:
                        value = (en["value"].value or "").strip()
                        if not value:
                            en["value"].error = strings.t("sr_value_needed")
                            en["value"].update()
                            return
                        step = dict(step, value=value)
                    order.append(step)
            if not order or order == [None]:
                fail("sr_nothing_added")
                return
            answer({"choice": "apply", "steps": order})

        def plain_choice(choice):
            return lambda e: answer({"choice": choice, "steps": []})

        def done(texts, mark):
            return [_note("%s %s" % (mark, t)) for t in texts]

        story = context["story"]
        return ft.AlertDialog(
            modal=True,
            title=_title(ft.Icons.PAUSE_CIRCLE_OUTLINE, strings.t("sr_missing_title")),
            content=ft.Container(width=640, content=ft.Column([
                _note("%s · %s" % (story.get("id"), case.get("title", "")), T.VIOLET_INK, True),
                _note(str(context.get("url") or "").split("?")[0]),
                _note(strings.t("sr_suggested" if proposal.get("steps") else "sr_no_suggestion")),
                ft.Column(done(before, "✓") + [column] + done(after, "○"), spacing=6,
                          height=300, scroll=ft.ScrollMode.AUTO),
                ghost_btn(strings.t("sr_add_step"), icon=ft.Icons.ADD, on_click=add),
                _note(strings.t("sr_no_expected_note")),
                error,
            ], spacing=8, tight=True)),
            actions=[danger_btn(strings.t("sr_stop"), on_click=plain_choice("stop")),
                     ghost_btn(strings.t("sr_skip_case"), on_click=plain_choice("skip")),
                     ghost_btn(strings.t("sr_continue"), on_click=plain_choice("continue")),
                     primary_btn(strings.t("sr_use_order"), on_click=apply)],
            actions_alignment=ft.MainAxisAlignment.END)

    return _wait(app, build, {"choice": "stop", "steps": []})


# ── the two points the Automation run stops at ─────────────────────────────

def review_cases(app, engine, project_dir, stories, cases, cb, accepted=None):
    """Flag the AI cases that need the user before anything is generated.
    Returns the cases to carry on with, or None when the user stopped.
    ``accepted`` (step_review.fingerprint) is what the user already saw on Check
    steps: those cases go on without asking again."""
    path = ai_source.csv_path(project_dir)
    ids = [str(s.id) for s in stories]

    def reload(current):
        saved = ai_source.load_saved(project_dir)
        if not saved and any(current.values()):
            cb(strings.t("sr_log_unreadable"), "warn")
            return current
        return {sid: saved.get(sid, []) for sid in ids}

    while not app._auto_stop:
        report = step_review.review(engine, stories, cases)
        try:
            ai_source.mark_issues(project_dir,
                                  {i["case_id"]: issue_text(i) for i in report["items"]})
        except OSError:
            cb(strings.t("sr_log_locked"), "warn")     # e.g. still open in Excel
        if not step_review.needs_review(report):
            return cases
        if accepted and not report["empty"] and all(
                accepted.get(cid) == steps
                for cid, steps in step_review.fingerprint(cases).items()):
            return cases
        cb(strings.t("sr_summary", ready=report["ready"],
                     bad=report["total"] - report["ready"]), "warn")
        choice = ask_review(app, report, path)
        if choice == "all":
            return cases
        if choice == "ready":
            return step_review.only_ready(cases, report)
        if choice == "recheck":
            cases = reload(cases)
        elif isinstance(choice, tuple):
            case = next((c for cs in cases.values() for c in cs
                         if str(c.get("id")) == choice[1]), None)
            edited = ask_edit(app, case.get("title", ""), case.get("steps") or []) if case else None
            if edited is not None:
                try:
                    if not step_review.replace_case_steps(project_dir, choice[1], edited):
                        cb(strings.t("sr_log_not_saved"), "warn")
                except OSError:
                    cb(strings.t("sr_log_locked"), "warn")
                cases = reload(cases)
        else:
            return None
    return None


def handle_missing(app, engine, context, cb):
    """explore_and_map's on_missing: suggest, ask, and hand the order back."""
    intent = context["intent"]
    cb(strings.t("sr_log_missing", step=str(intent.get("target") or "")[:60]), "warn")
    try:
        proposal = step_review.propose_steps(
            engine, context["story"], context["case"], intent, context["url"],
            context["elements"], context["have_creds"])
    except (engine.CreditBalanceError, engine.StopRequested):
        raise
    except Exception as ex:     # noqa: BLE001 - the user can still decide
        cb(str(ex)[:160], "warn")
        proposal = {"steps": [], "replaces": False}
    answer = ask_missing(app, context, proposal)
    if answer["choice"] == "stop":
        app._stop_automation()
        return answer
    arabic = bool(getattr(engine, "_is_arabic_out", lambda: False)())
    answer["steps"] = [step_review.to_intent(s, intent.get("from_steps"), arabic)
                       if isinstance(s, dict) else s for s in answer["steps"]]
    return answer
