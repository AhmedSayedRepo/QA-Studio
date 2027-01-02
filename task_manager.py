"""task_manager.py — the "Task Manager" screen.

Two independent tools, both scoped to a sprint/iteration (matching the app's
existing convention — see Sprint Plan / Sprint Report — rather than a raw date
range, since Original Estimate / Completed Work aren't themselves timestamped
fields in Azure DevOps):

  1. Task workload report — pick a sprint + a project member, and see every
     'Task' work item assigned to them in that sprint, with Original Estimate
     and Completed Work summed (plus a per-task breakdown table).
     It follows the tracker: on Jira (result["tracker"] == "jira") the table, the
     files and the email show Jira's own details, and a task can be updated from
     its row (task_update_ui).
  2. Bulk child-task creation — pick the same sprint, select one or more User
     Stories in it, give each one its own child-Task title, and assign every
     new task to one chosen member in a single run.

Self-contained: own `_tm_*` state, reuses regression.py's checkbox multiselect
/ id-link / avatar helpers and engine.py's Azure calls. main.py imports this
module and dispatches `screen(app)` for the "task_manager" nav tab.
"""
import os
import re
import json
import threading
from datetime import date, datetime, timedelta

import flet as ft
import theme as T
import engine as E
import backend_setup
import strings
import task_update_ui
import image_assets
from xml.sax.saxutils import escape as _xml_escape

# A story can get up to this many child tasks in one "Create child tasks" run
# (a batch/patch of tasks per story) — keeps a single run bounded and the UI
# from growing unboundedly if someone clicks "Add another task" repeatedly.
_TM_CT_MAX_ROWS = 10

# How long Calculate waits for Azure DevOps before giving up and surfacing a
# timeout error, rather than leaving the button stuck on "Calculating…"
# forever if the request itself hangs (not a Python exception — see the
# watchdog note in _calc_report). Module-level so a test can shrink it.
_TM_REPORT_TIMEOUT_S = 90

# The org's standard full-time workload: 170 hours in an average month —
# used as a separate "how does Completed Work compare to a normal month's
# capacity" benchmark, alongside (never replacing) the existing Original
# Estimate-based Remaining figure, for BOTH scope modes:
#   - Date range mode: prorated over the picked start/end dates.
#   - Sprint mode: prorated over the SPRINT's own start/finish dates (from
#     Azure DevOps' iteration data — see engine.fetch_iterations), not the
#     count of tasks in it, since a sprint can run short or long.
# Calendar days (not business/working days) — a fixed, explicit choice, since
# 170h/month is itself an average-month figure, not tied to any specific
# month's actual weekday count.
_TM_MONTHLY_BENCHMARK_HOURS = 170.0
_TM_AVG_DAYS_PER_MONTH = 30.44   # 365.25 / 12 — the standard average month length


def _tm_benchmark_hours(days):
    """Prorated share of the 170h/month benchmark for a `days`-long period
    (inclusive of both endpoints — see _tm_period_days). Returns None if
    `days` is unknown/non-positive (e.g. a sprint with no dates configured
    in Azure DevOps), so callers can show "—" instead of a misleading 0."""
    if not days or days <= 0:
        return None
    return _TM_MONTHLY_BENCHMARK_HOURS / _TM_AVG_DAYS_PER_MONTH * days


def _tm_fmt_date(s):
    """"YYYY-MM-DD" -> "Jul 1, 2026" for the benchmark-period caption below
    the KPI strip — falls back to the raw string (or an em dash) rather than
    raising if it's missing/malformed. Built from `d.strftime("%b")` plus
    `d.day`/`d.year` interpolated directly (rather than strftime's "%-d"/
    "%#d" no-leading-zero flag, which is spelled differently on Linux/macOS
    vs Windows glibc — this app runs on Windows, where "%-d" raises) — no
    leading zero ever appears in the first place, so there's nothing fragile
    to strip back out afterward."""
    try:
        if not s:
            return "—"
        d = date.fromisoformat(s)
        return f"{d.strftime('%b')} {d.day}, {d.year}"
    except Exception:
        return s or "—"


def _tm_period_days(start_str, end_str):
    """Inclusive calendar-day count between two "YYYY-MM-DD" strings (a
    sprint that runs Mon-Fri of one week is 5 days IN THE SENSE OF ITS OWN
    date span here — both start and end date count, matching how a "Sprint
    lasts 14 days" is normally meant). Returns None if either date is
    missing/unparseable rather than raising, since callers treat that as
    "benchmark not available" instead of a hard error."""
    try:
        if not (start_str and end_str):
            return None
        return (date.fromisoformat(end_str) - date.fromisoformat(start_str)).days + 1
    except Exception:
        return None


def _tm_default_row(st):
    """A fresh, empty per-task row for the bulk child-task creation section.
    `st` is the story dict (for the default "Testing - <story title>" title).

    Azure uses title/due/estimate/completed. Non-Azure (Jira/Xray) uses
    `summary` + `type_id` (work type) + `fields` ({field_id: value}, state-backed
    so inline edits survive re-renders) + `shown` (which optional fields are
    displayed). Both sets coexist harmlessly; the create path reads whichever
    the backend needs."""
    return {"title": f"Testing - {st.get('title', '')}", "due": "",
            "estimate": "", "completed": "",
            "summary": "", "type_id": "", "fields": {}, "shown": []}


def _tm_display_name(app, email):
    """Resolve a project member's email to their display name, via the same
    member cache the 'Assigned to' dropdown is built from — falls back to the
    raw email if the cache hasn't loaded yet or the address isn't a match.
    Used everywhere the workload report shows WHO it's for (exports, email,
    filenames), so a Task Manager report reads like "Ahmed Sayed" instead of
    "ahmed@example.com", the way the rest of the app's reports do."""
    email = (email or "").strip()
    for m in (getattr(app, "_members_cache", None) or []):
        if (m.get("email") or "").lower() == email.lower():
            return m.get("name") or email
    for m in (getattr(app, "_tm_members_full", None) or []):        # Jira: an account id
        if m["id"] == email:
            return m["name"]
    return email


def _is_jira(res):
    return res.get("tracker") == "jira"


def _has_hours(res):
    return any(res.get(k) for k in ("total_original_estimate", "total_completed_work", "total_remaining_work"))


def _state_colors(task):
    """A status in the team's own words gets the colour of what it means in Jira."""
    from email_style import status_colors
    found = status_colors(task["state"])
    if found == status_colors("") and task.get("state_kind"):
        found = status_colors({"done": "done", "wip": "in progress", "todo": "to do"}[task["state_kind"]])
    return found


def _init(app):
    for k, v in (
        ("_tm_iterations", []), ("_tm_iter_loading", False), ("_tm_iter_for", None),
        ("_tm_iteration", ""),
        # Explicit toggle between the two ways to scope Calculate (Section 2)
        # — "sprint" or "dates". Only the active mode's value is used; the
        # inactive one is visibly de-emphasized in the UI (see screen()) but
        # its state is kept, not wiped, so flipping back and forth doesn't
        # lose what was typed. Dates are two "YYYY-MM-DD" strings, same
        # convention as ai_usage_screen's range.
        ("_tm_scope_mode", "sprint"),
        # Bumped once at the top of every screen() call (a FULL rebuild),
        # captured by that call's _sync_report_dynamic/_sync_ct_dynamic
        # closures as their "epoch". See the note beside the bump in
        # screen() for why this exists — it lets a closure from an older,
        # superseded screen() notice it's stale and fall back to a full
        # app.render() instead of silently updating a dead, detached cell.
        ("_tm_screen_epoch", 0),
        ("_tm_start_date", ""), ("_tm_end_date", ""),
        # workload-report section
        ("_tm_report_user", ""), ("_tm_report_busy", False),
        # Bumped by every _calc_report call and captured by that call's
        # background thread — a fetch whose generation no longer matches
        # app._tm_report_gen by the time it finishes was superseded by a
        # later Calculate click (e.g. a slow org-wide date-range query still
        # in flight when the user switches to Sprint mode and clicks
        # Calculate again) and must not touch busy/result/msg at all, so a
        # stale completion can never clobber a newer one or leave the button
        # stuck showing "Calculating…" forever.
        ("_tm_report_gen", 0),
        ("_tm_report_result", None), ("_tm_report_msg", None),
        ("_tm_report_export_msg", None),
        ("_tm_report_email_to", ""), ("_tm_report_email_open", False),
        ("_tm_report_emailing", False),
        # bulk child-task section
        ("_tm_ct_stories", []), ("_tm_ct_stories_loading", False),
        ("_tm_ct_stories_for", None),
        ("_tm_ct_selected", []), ("_tm_ct_open", False),
        # _tm_ct_rows: {story_id: [{"title","due","estimate","completed"}, ...]}
        # — a LIST per story so each selected story can get a batch/patch of
        # up to _TM_CT_MAX_ROWS child tasks in one run, not just one.
        ("_tm_ct_rows", {}), ("_tm_ct_user", ""),
        ("_tm_ct_busy", False), ("_tm_ct_result", None), ("_tm_ct_msg", None),
        # Non-Azure (Jira/Xray) sub-task CREATE: work types + per-type create
        # fields, both project-level. Rows gain summary/type_id/fields/shown
        # (see _tm_default_row) so each sub-task can pick a work type and fill
        # any Jira Details field inline — no modal.
        ("_tm_worktypes", []), ("_tm_worktypes_loading", False),
        ("_tm_worktypes_for", None), ("_tm_createschema", {}),
        # members WITH account id (the name/email cache can't set a Jira user
        # field — that needs the accountId), for the inline assignee/reporter.
        ("_tm_members_full", []),
    ):
        if not hasattr(app, k):
            setattr(app, k, v)


def _date_field(app, label, value_str, on_pick, on_after=None, disabled=False, min_date=None):
    """Click-to-open calendar field backed by ft.DatePicker (Flet's native
    date overlay) — same pattern as ai_usage_screen._date_field (plain
    caption label above the box, not a floating Material label, which was
    getting clipped on dense fields). Unlike the AI Usage report's date
    range (which can never exceed today), a Task's Due Date is a future
    deadline, so this allows several years ahead and has no lower/upper
    bound tied to "today" beyond a sane calendar window.
    `disabled=True` mutes the box and stops it from opening the picker —
    used by the Task Manager sprint/date-range toggle so the inactive side
    reads as visibly inert instead of just as clickable as the active one.
    `min_date` ("YYYY-MM-DD"), if given, becomes the calendar's earliest
    selectable day — used to stop End date from ever being picked before
    Start date, rather than only catching it after the fact."""
    try:
        val = date.fromisoformat(value_str) if value_str else date.today()
    except Exception:
        val = date.today()

    try:
        first = date.fromisoformat(min_date) if min_date else date(2020, 1, 1)
    except Exception:
        first = date(2020, 1, 1)
    if val < first:
        val = first

    ink = T.INK_3 if disabled else (T.INK if value_str else T.INK_3)
    value_text = ft.Text(value_str or strings.t("tm_pick_date"), size=12.5, weight=ft.FontWeight.W_600,
                         color=ink, font_family=T.F_MONO)
    box = ft.Container(
        ft.Row([ft.Icon(ft.Icons.CALENDAR_MONTH_OUTLINED, size=15,
                       color=T.INK_3), value_text], spacing=8),
        width=150, height=40, padding=ft.Padding.symmetric(horizontal=12),
        alignment=ft.Alignment.CENTER_LEFT,
        border=ft.Border.all(1, T.BORDER), border_radius=T.R,
        bgcolor=(T.BORDER_2 if disabled else T.CARD_2), opacity=(0.55 if disabled else 1.0))

    def _changed(e):
        d = e.control.value
        if d:
            # Same off-by-one DatePicker quirk worked around in
            # ai_usage_screen._date_field (flet-dev/flet#6145, still open as
            # of Flet 0.85.3): on_change reports one day earlier than tapped.
            d = d + timedelta(days=1)
            on_pick(d.strftime("%Y-%m-%d"))
        if on_after:
            on_after()
        else:
            app.ui_safe(app.render)

    dp = ft.DatePicker(value=val, first_date=first,
                       last_date=date(date.today().year + 5, 12, 31), on_change=_changed)

    def _open(e):
        try:
            app.page.overlay[:] = [c for c in app.page.overlay
                                   if not isinstance(c, ft.DatePicker)]
        except Exception:
            pass
        try:
            app.page.overlay.append(dp)
            dp.open = True
            app.page.update()
        except Exception:
            pass
        try:
            app.page.open(dp)
        except Exception:
            pass

    # GestureDetector raises at runtime if it has zero event handlers wired —
    # a disabled field has nothing to click, so skip wrapping it at all
    # rather than passing on_tap=None (which trips that requirement).
    clickable = box if disabled else ft.GestureDetector(content=box, on_tap=_open)
    return ft.Column([
        ft.Text(label, size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
        clickable,
    ], spacing=6, tight=True)


def _sprint_num(text):
    m = re.search(r"[Ss]print\s*\d+", text or "")
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else ""


def _tm_scope_label(res):
    """Human-readable "which period" label for a workload-report result — a
    sprint number if Calculate was scoped to one, otherwise the date range
    that was used instead (Calculate now accepts either). Used everywhere the
    report shows/exports WHAT period it covers, so those spots don't each
    re-derive the sprint-vs-dates fallback themselves."""
    sp = _sprint_num(res.get("iteration", "")) or res.get("iteration", "")
    return sp or res.get("date_range", "") or "report"


def _sort_key(it):
    m = re.search(r"\d+", _sprint_num(it.get("name", "")) or _sprint_num(it.get("path", "")))
    return int(m.group(0)) if m else -1


def _load_iterations(app):
    if not (app.connected and app.project):
        return
    if app._tm_iter_loading or getattr(app, "_tm_iter_for", None) == app.project:
        return
    app._tm_iter_loading = True
    _proj = app.project
    app._tm_iter_for = _proj

    def _work():
        try:
            its = backend_setup.fetch_sprints(app, _proj) or []
        except Exception:
            its = []
        if any(it.get("label") for it in its):
            sprints = list(its)      # Jira: full names, already active → future → closed
        else:
            sprints = [it for it in its
                       if (_sprint_num(it.get("name", "")) or _sprint_num(it.get("path", "")))] or its
            sprints.sort(key=lambda it: (_sort_key(it) < 0, _sort_key(it)))
        app._tm_iter_loading = False
        if app.project != _proj:
            app._tm_iter_for = None
            return
        app._tm_iterations = sprints
        # Full render, NOT an in-place cell sync: the Sprint dropdown lives in
        # the static section header (outside _report_dynamic_cell/_ct_section),
        # so only a full render actually shows the freshly-loaded sprints — an
        # in-place refresh left the dropdown empty after a backend switch.
        app.ui_safe(app.render)
    threading.Thread(target=_work, daemon=True).start()


def _load_members(app):
    if (app.project and not getattr(app, "_members_loading", False)
            and (getattr(app, "_members_cache", None) is None
                 or getattr(app, "_members_cache_project", None) != app.project)):
        app._members_loading = True
        _proj_for_members = app.project

        def _work(_proj=_proj_for_members):
            try:
                mem = backend_setup.fetch_project_members(app, _proj)
            except Exception as _ex:
                try:
                    import diag_log
                    diag_log.log("task_manager._load_members", _ex)
                except Exception:
                    pass
                mem = []
            app._members_cache = mem
            app._members_cache_project = _proj
            app._members_loading = False
            app.ui_safe(app.render)
        threading.Thread(target=_work, daemon=True).start()


def _load_worktypes(app):
    """Non-Azure only: the project's sub-task WORK TYPES + the create-field
    schema for each, so the inline create rows can offer a work-type dropdown
    and a fillable field picker. Project-level (not per-story), cached; fetched
    once per project. Silent/empty on failure — the row still creates via the
    backend's default sub-task type."""
    if not app.project:
        return
    if (getattr(app, "_tm_worktypes_for", None) == app.project
            or app._tm_worktypes_loading):
        return
    app._tm_worktypes_loading = True
    app._tm_worktypes_for = app.project

    def _work():
        wts, schema, full = [], {}, []
        try:
            be = backend_setup.get_backend(app)
            # People first: the report's "Assigned to" list waits for them.
            try:
                full = [{"id": u.id, "name": (u.display_name or u.email or u.id)}
                        for u in be.fetch_project_members(app.project)]
            except Exception:
                full = []
            if full and app._tm_worktypes_for == app.project:
                app._tm_members_full = full
                app.ui_safe(app.render)
            wts = be.subtask_work_types(app.project) or []
            for w in wts:
                try:
                    schema[w["id"]] = be.subtask_create_field_schema(
                        app.project, w["id"]) or []
                except Exception:
                    schema[w["id"]] = []
        except Exception as _ex:
            try:
                import diag_log
                diag_log.log("task_manager._load_worktypes", _ex)
            except Exception:
                pass
        app._tm_worktypes = wts
        app._tm_createschema = schema
        app._tm_members_full = full
        app._tm_worktypes_loading = False
        if app._tm_worktypes_for == app.project:
            # Full render: the work-type dropdown + assignee/reporter people
            # pickers must show the freshly-loaded options; an in-place cell
            # sync alone left the assignee picker empty (couldn't pick anyone).
            app.ui_safe(app.render)
    threading.Thread(target=_work, daemon=True).start()


def _load_stories(app):
    """Stories for the child-task picker, for the currently selected sprint —
    cached per (project, iteration) pair (same guard shape as _load_iterations,
    so switching sprints doesn't re-fire while a fetch is already in flight)."""
    it = app._tm_iteration
    if not (app.connected and app.project and it):
        return
    key = (app.project, it)
    if app._tm_ct_stories_loading or getattr(app, "_tm_ct_stories_for", None) == key:
        return
    app._tm_ct_stories_loading = True
    app._tm_ct_stories_for = key

    def _work():
        try:
            rows = backend_setup.fetch_stories_in_sprint(app, it) or []
        except Exception:
            rows = []
        app._tm_ct_stories_loading = False
        if (app.project, app._tm_iteration) != key:
            app._tm_ct_stories_for = None
            return
        app._tm_ct_stories = rows
        app.ui_safe(app.render)
    threading.Thread(target=_work, daemon=True).start()


def _calc_report(app, on_update=None):
    """`on_update`, if given, replaces `app.render()` as the thing that gets
    run (still via `app.ui_safe`, so it's safe to call from the background
    thread below) after each state change — lets the Task Manager screen pass
    in a small targeted cell-rebuild instead of a full-page rebuild for every
    click of Calculate, so this button no longer forces the whole nav+screen
    tree to redraw just to show a spinner or a result."""
    _target = on_update or app.render

    def _upd():
        app.ui_safe(_target)

    if getattr(app, "readonly", False):
        app._tm_report_msg = ("err", strings.t("tm_err_role"))
        _upd()
        return
    mode = getattr(app, "_tm_scope_mode", "sprint")
    it = app._tm_iteration
    start = (app._tm_start_date or "").strip()
    end = (app._tm_end_date or "").strip()
    user = app._tm_report_user
    # Calculate is scoped by the explicit Sprint/Date range toggle, not by
    # which fields merely happen to be filled in — so switching the toggle
    # to "Sprint" always uses the sprint, ignoring stale dates left over from
    # "Date range" mode, and vice versa.
    use_dates = (mode == "dates")
    if use_dates:
        it = ""
    else:
        start = end = ""
    if not it and not use_dates:
        app._tm_report_msg = ("err", strings.t("tm_err_pick_sprint"))
        _upd()
        return
    if use_dates and not (start and end):
        app._tm_report_msg = ("err", strings.t("tm_err_pick_dates"))
        _upd()
        return
    if use_dates and end < start:
        app._tm_report_msg = ("err", strings.t("tm_end_after_start"))
        _upd()
        return
    if not user:
        app._tm_report_msg = ("err", strings.t("tm_err_pick_person"))
        _upd()
        return
    # A new generation for THIS click — captured by _work() below and checked
    # again when the fetch finishes. Switching Sprint<->Date range and
    # clicking Calculate again starts a brand-new fetch without waiting for
    # an earlier one to finish (the date-range branch below queries an
    # entire project's Task history with no server-side assignee filter, so
    # it can legitimately take a long time on an active project — the app
    # must not look "stuck" behind it just because an older, abandoned fetch
    # hasn't returned yet). Only the LATEST generation's completion is
    # allowed to touch busy/result/msg; anything older is discarded quietly.
    app._tm_report_gen = getattr(app, "_tm_report_gen", 0) + 1
    my_gen = app._tm_report_gen
    app._tm_report_busy = True
    app._tm_report_result = None
    app._tm_report_msg = None
    _upd()

    # Belt-and-suspenders alongside the generation guard above: that guard
    # only helps once SOME newer click supersedes a stuck one — it does
    # nothing if the fetch itself simply never returns (a genuine network
    # stall/hang against Azure DevOps, not a Python exception — confirmed via
    # diagnostics.log showing no exception at all logged for a real "stuck"
    # report, which rules out a silently-swallowed crash and points at the
    # request itself hanging). A `requests` call CAN still block forever
    # past its own `timeout=` in rare cases (DNS hangs, some proxy/firewall
    # states) since that timeout only bounds socket read/connect stalls, not
    # every failure mode. This watchdog guarantees the BUTTON recovers within
    # a bounded time regardless: if `_work()` hasn't finished by the
    # deadline, treat it exactly like a superseded click — bump the
    # generation (so the fetch's eventual, late completion is discarded by
    # the same check in `_work()`, never applies stale state) — and surface
    # a clear, actionable message instead of leaving "Calculating…" up
    # forever with no way to tell if it's working or frozen.
    def _give_up():
        if getattr(app, "_tm_report_gen", 0) != my_gen or not app._tm_report_busy:
            return   # already finished (or superseded) on its own
        app._tm_report_gen = my_gen + 1
        app._tm_report_busy = False
        app._tm_report_msg = ("err",
            strings.t("tm_err_timeout", store=backend_setup.story_store_label(app)))
        _upd()

    watchdog = threading.Timer(_TM_REPORT_TIMEOUT_S, _give_up)
    watchdog.daemon = True
    watchdog.start()

    def _work():
        try:
            if it:
                res = backend_setup.fetch_task_stats(app, iteration_path=it, assignee=user)
            else:
                res = backend_setup.fetch_task_stats(app, assignee=user,
                                                     start_date=start, end_date=end)
            if it and not backend_setup.is_azure(app.creds):
                # Jira's path of a sprint is a number: say its name.
                res["iteration"] = next((s["name"] for s in app._tm_iterations if s.get("path") == it), it)
            res["assignee_name"] = _tm_display_name(app, res.get("assignee", ""))
            err = None
        except Exception as ex:
            res = None
            err = str(ex)[:160]
        finally:
            watchdog.cancel()   # fetch finished before the deadline — no-op if it already fired
        if getattr(app, "_tm_report_gen", 0) != my_gen:
            return   # superseded by a newer click, or the watchdog already gave up
        if res is not None:
            app._tm_report_result = res
            if res.get("count", 0) == 0:
                app._tm_report_msg = ("err", strings.t("tm_err_no_tasks"))
            elif _is_jira(res) and not _has_hours(res):
                app._tm_report_msg = ("warn", strings.t("tm_no_hours"))
        else:
            app._tm_report_msg = ("err", strings.t("tm_err_load_stats", err=err))
        app._tm_report_busy = False
        _upd()
    threading.Thread(target=_work, daemon=True).start()


def _create_tasks(app):
    # Refresh the Create-tasks SECTION in place (button/banner/errors) rather
    # than a full app.render(), which resets the scroll to the top (scroll_to is
    # a no-op on Flet 0.85). Falls back to a full render if the in-place hook
    # isn't available (e.g. the screen was rebuilt out from under us).
    def _refresh():
        fn = getattr(app, "_tm_sync_ct_section", None)
        app.ui_safe(fn if callable(fn) else app.render)

    if getattr(app, "readonly", False):
        app._tm_ct_msg = ("err", strings.t("tm_err_role"))
        _refresh()
        return
    sel = list(app._tm_ct_selected or [])
    user = app._tm_ct_user
    if not sel:
        app._tm_ct_msg = ("err", strings.t("tm_err_pick_story"))
        _refresh()
        return
    stories_by_id = {s["id"]: s for s in app._tm_ct_stories}

    # Non-Azure sub-task mode: create each row as a sub-task of its chosen work
    # type with the inline-filled fields. Assignee is a per-field option here,
    # so the global "Assign all to" is NOT required (unlike the Azure path).
    try:
        _be = backend_setup.get_backend(app)
        _subtask_mode = bool(_be.supports("edit_subtasks"))
    except Exception:
        _be, _subtask_mode = None, False

    if _subtask_mode:
        plan = []   # (sid, parent_key, type_id, summary, fields)
        for sid in sel:
            st = stories_by_id.get(sid, {})
            for row in (app._tm_ct_rows.get(sid) or [])[:_TM_CT_MAX_ROWS]:
                summ = (row.get("summary") or "").strip()
                if not summ:
                    continue
                plan.append((sid, st.get("id") or sid, row.get("type_id") or "",
                             summ, dict(row.get("fields") or {})))
        if not plan:
            app._tm_ct_msg = ("err", strings.t("tm_err_add_summary"))
            _refresh()
            return
        app._tm_ct_busy = True
        app._tm_ct_result = None
        app._tm_ct_msg = None
        _refresh()

        def _work_sub():
            made, errors = 0, []
            for sid, parent, tid, summ, fields in plan:
                try:
                    _be.create_subtask(app.project, parent, tid, summ, fields)
                    made += 1
                except Exception as ex:
                    errors.append(f"{sid} · {summ}: {str(ex)[:400]}")
            app._tm_ct_result = {"ok": made, "errors": errors}
            if made and not errors:
                app._tm_ct_msg = ("ok", strings.t("tm_created_subtasks", n=made))
            elif made and errors:
                app._tm_ct_msg = ("warn", strings.t("tm_created_some_failed", n=made, f=len(errors)))
            else:
                app._tm_ct_msg = ("err", strings.t("tm_failed_details", n=len(errors)))
            app._tm_ct_busy = False
            _refresh()
        threading.Thread(target=_work_sub, daemon=True).start()
        return

    if not user:
        app._tm_ct_msg = ("err", strings.t("tm_err_pick_assignee"))
        _refresh()
        return
    items = []
    for sid in sel:
        st = stories_by_id.get(sid, {})
        rows = app._tm_ct_rows.get(sid) or [_tm_default_row(st)]
        for row in rows[:_TM_CT_MAX_ROWS]:
            title = (row.get("title") or f"Testing - {st.get('title', '')}").strip()
            if not title:
                continue
            items.append({
                "story_id": sid, "title": title, "assigned_to": user,
                "due_date": (row.get("due") or "").strip(),
                "original_estimate": row.get("estimate"),
                "completed_work": row.get("completed"),
            })
    if not items:
        app._tm_ct_msg = ("err", strings.t("tm_err_nothing_create"))
        _refresh()
        return

    app._tm_ct_busy = True
    app._tm_ct_result = None
    app._tm_ct_msg = None
    _refresh()

    def _work():
        try:
            res = backend_setup.create_child_tasks(app, items, app.project)
            app._tm_ct_result = res
            if res.get("ok"):
                app._tm_ct_msg = ("ok", strings.t("tm_created_tasks", n=res['ok']))
            if res.get("errors"):
                app._tm_ct_msg = ("err", strings.t("tm_failed_details", n=len(res['errors'])))
        except Exception as ex:
            app._tm_ct_msg = ("err", strings.t("tm_err_create_tasks", err=str(ex)[:160]))
        app._tm_ct_busy = False
        _refresh()
    threading.Thread(target=_work, daemon=True).start()


def _status_banner(msg, busy):
    if not msg or busy:
        return None
    kind, text = msg
    # Three tones, not two: a "warn" (e.g. "no hours in Jira") is informational —
    # in error-red a successful report looked like a failure.
    ok = (kind == "ok")
    warn = (kind == "warn")
    colour = T.GREEN if ok else (T.AMBER if warn else T.RED)
    soft = T.GREEN_SOFT if ok else (T.AMBER_SOFT if warn else T.RED_SOFT)
    icon = (ft.Icons.CHECK_CIRCLE if ok else
            ft.Icons.INFO_OUTLINE if warn else ft.Icons.ERROR_OUTLINE)
    return ft.Container(
        ft.Row([ft.Icon(icon, color=colour, size=18),
               ft.Text(text, color=colour, size=12.5, expand=True)],
              spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(vertical=11, horizontal=14),
        margin=ft.Margin.only(top=14), border_radius=T.R,
        bgcolor=soft)


def _tm_out_dir():
    import platform_caps as _pc
    d = os.path.join(_pc.export_base_dir(), "QA Studio", "Task Manager Reports")
    os.makedirs(d, exist_ok=True)
    return d


def _tm_stamp(app, res):
    """Shared filename base for every export (Excel/PDF/JSON) and email
    attachment of the workload report — includes "Workload" explicitly so
    the file reads as e.g. "MyProject_Workload_Sprint42_ahmed.xlsx", not just
    "MyProject_Sprint42_ahmed.xlsx", which on its own didn't say what kind of
    report it was once saved outside the app (next to other QA Studio
    exports in the same folder)."""
    scope = _tm_scope_label(res)
    who = (res.get("assignee_name") or res.get("assignee", "") or "").split("@")[0] or "report"
    base = f"{app.project}_Workload_{scope}_{who}"
    return re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_") or "task_workload_report"


def _tm_export_json(app, res):
    p = os.path.join(_tm_out_dir(), _tm_stamp(app, res) + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    return p


def _parent_name(task):
    return " ".join(x for x in (task.get("parent_id"), task.get("parent_title")) if x)


def _tm_export_xlsx(app, res):
    from openpyxl import Workbook
    import excel_style as X
    from datetime import datetime as _dt
    wb = Workbook()
    ws = wb.active
    ws.title = "Task Report"
    X.start(ws)
    # (heading, kind, value of a task, narrowest and widest)
    state = ("State", "center", lambda t: t["state"], (14, 24))
    if _is_jira(res):
        cols = [("Key", "text", lambda t: t["id"], (14, 20)), ("Type", "text", lambda t: t["type"], (12, 20)),
                ("Summary", "text", lambda t: t["title"], (30, 60)), ("Parent", "text", _parent_name, (24, 46)),
                ("Priority", "text", lambda t: t["priority"], (12, 18)), ("Due date", "text", lambda t: t["due"], (14, 18)),
                ("Status",) + state[1:], ("Original estimate (h)", "number", lambda t: t["original_estimate"], (16, 26)),
                ("Time logged (h)", "number", lambda t: t["completed_work"], (16, 24)),
                ("Remaining (h)", "number", lambda t: t["remaining_work"], (16, 24))]
        totals = ("total_original_estimate", "total_completed_work", "total_remaining_work")
    else:
        cols = [("Task ID", "text", lambda t: t["id"], (14, 20)), ("Title", "text", lambda t: t["title"], (30, 60)),
                ("Story", "text", lambda t: t.get("parent_title") or "", (24, 46)), state,
                ("Original Estimate (h)", "number", lambda t: t["original_estimate"], (16, 28)),
                ("Completed Work (h)", "number", lambda t: t["completed_work"], (16, 26))]
        totals = ("total_original_estimate", "total_completed_work")
    kinds = [c[1] for c in cols]
    state_at = len(cols) - len(totals)              # the status, then the hours
    formats = {c: X.HOURS for c in range(state_at + 1, len(cols) + 1)}
    r = 1
    for k, v in (("Project", app.project), ("Sprint", res.get("iteration", "")),
                 ("Assigned to", res.get("assignee_name") or res.get("assignee", "")),
                 ("Tasks", res.get("count", len(res.get("tasks", [])))),
                 ("Generated", _dt.now().strftime("%Y-%m-%d %H:%M"))):
        ws.cell(r, 1, k)
        ws.cell(r, 2, v)
        r += 1
    X.info(ws, r - 1, len(kinds))
    r += 1
    for c, col in enumerate(cols, 1):
        ws.cell(r, c, col[0])
    X.header(ws, r, kinds)
    head_row = r
    r += 1
    for t in res.get("tasks", []):
        for c, col in enumerate(cols, 1):
            ws.cell(r, c, col[2](t))
        X.body(ws, r, kinds, formats, muted=(4 if _is_jira(res) else 3,))
        X.link(ws.cell(r, 1), backend_setup.item_url(app, t["id"]))
        X.chip(ws.cell(r, state_at), _state_colors(t))
        r += 1
    ws.cell(r, state_at, "TOTAL")
    for c, key in enumerate(totals, state_at + 1):
        ws.cell(r, c, res.get(key, 0))
    X.total(ws, r, kinds, formats)
    X.finish(ws, head_row, r - 1, [c[3] for c in cols])
    p = os.path.join(_tm_out_dir(), _tm_stamp(app, res) + ".xlsx")
    E.xlsx_literal_strings(wb)          # tracker titles must never become formulas
    wb.save(p)
    return p


def _tm_export_pdf(app, res):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet
    import regression as R
    fn = R._pdf_font()
    styles = getSampleStyleSheet()
    for sn in ("Title", "Normal"):
        try:
            styles[sn].fontName = fn
        except Exception:
            pass
    p = os.path.join(_tm_out_dir(), _tm_stamp(app, res) + ".pdf")
    doc = SimpleDocTemplate(p, pagesize=A4, topMargin=18 * mm, bottomMargin=18 * mm)
    elems = [Paragraph(R._ar("Task Workload Report"), styles["Title"]),
             # Paragraph parses its text as markup (<img>, <a>, <font>): escape
             # the tracker values so a name cannot inject tags.
             Paragraph(R._ar(_xml_escape(f"{app.project} · {res.get('iteration', '')} · "
                                         f"{res.get('assignee_name') or res.get('assignee', '')} · "
                                         f"Tasks: {res.get('count', len(res.get('tasks', [])))}")),
                       styles["Normal"]),
             Spacer(1, 8 * mm)]
    if _is_jira(res):
        data = [["Key", "Type", "Summary", "Status", "Due", "Est.", "Logged", "Left"]]
        for t in res.get("tasks", []):
            data.append([t["id"], R._ar(t["type"][:13]), R._ar(t["title"][:38]), R._ar(t["state"][:17]), t["due"],
                         f"{t['original_estimate']:g}", f"{t['completed_work']:g}", f"{t['remaining_work']:g}"])
        data.append(["", "", "", "TOTAL", ""] + [f"{res.get(k, 0):g}" for k in (
            "total_original_estimate", "total_completed_work", "total_remaining_work")])
        widths = [22, 18, 58, 28, 22, 12, 16, 12]
    else:
        data = [["ID", "Title", "Story", "State", "Est.", "Completed"]]
        widths = [14, 62, 40, 20, 18, 22]
    for t in [] if _is_jira(res) else res.get("tasks", []):
        data.append([str(t["id"]), R._ar((t["title"] or "")[:44]),
                    R._ar((t.get("parent_title") or "")[:28]), t["state"],
                    f"{t['original_estimate']:g}", f"{t['completed_work']:g}"])
    if not _is_jira(res):
        data.append(["", "", "", "TOTAL",
                     f"{res.get('total_original_estimate', 0):g}",
                     f"{res.get('total_completed_work', 0):g}"])
    tbl = Table(data, colWidths=[w * mm for w in widths],
               repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#3A57D6")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), fn),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E6E8F1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#F6F8FC")]),
        ("FONTNAME", (3, -1), (-1, -1), fn),
    ]))
    elems.append(tbl)
    doc.build(elems)
    return p


def _tm_report_html(app, res):
    """HTML of the task workload email, in the look every email shares (email_style).
    Titles, names and states come from the tracker, where anyone with edit access can
    put HTML in them, so every one is escaped."""
    import email_style as S
    import regression as R
    tasks = res.get("tasks", [])
    cap = 150           # cut like every email's list; the attached Excel and PDF have them all
    jira = _is_jira(res)

    def more(t):
        """Under the title: the story, and on Jira also the type, the priority and the due date."""
        bits = [t["type"], t["priority"], t["due"] and "due " + t["due"], _parent_name(t)] if jira else [t.get("parent_title")]
        return "".join(f" &middot; {S.esc(b)}" for b in bits if b)

    rows = [[f"<div style='font-weight:600'>{S.esc(t['title']) or '—'}</div><div style='font-size:12.5px;color:{S.INK2};"
             f"margin-top:2px'><a href='{S.esc(backend_setup.item_url(app, t['id']) or R._wi_url(app.project, t['id']))}' style='color:{S.BRAND_INK};"
             f"text-decoration:none'>{S.esc(t['id'])}</a>"
             + more(t) + "</div>",
             S.tint(S.esc(t["state"])), f"{t['original_estimate']:g}", S.tint(f"{t['completed_work']:g}", S.INK, True)]
            + ([f"{t['remaining_work']:g}"] if jira else []) for t in tasks[:cap]]
    listing = S.listing(["Task and its story", ("Status", "left", 37), ("Est.", "right", 18), ("Logged", "right", 24),
                         ("Left", "right", 21)] if jira else
                        ["Task and its story", ("State", "left", 42), ("Est.", "right", 24), ("Completed", "right", 34)], rows)
    kind = "Task Workload Report"
    footer = E.email_footer_html(logo=20) + "<div>The full report is attached as Excel and PDF.</div>"
    return S.page(
        S.masthead("Workload summary", f"{datetime.now():%Y-%m-%d %H:%M}", E._logo_tag(40))
        + S.hero(kind, f"{S.esc(_tm_scope_label(res))} &middot; {S.esc(res.get('assignee_name') or res.get('assignee', ''))}")
        + "<tr><td style='padding:18px 28px 0'>" + S.metrics([
            ("Tasks", res.get("count", 0), S.INK, ""),
            ("Original estimate", f"{res.get('total_original_estimate', 0):g}h", S.BRAND_INK, ""),
            ("Time logged" if jira else "Completed", f"{res.get('total_completed_work', 0):g}h", S.GREEN, "")]
            + ([("Remaining", f"{res.get('total_remaining_work', 0):g}h", S.INK, "")] if jira else [])) + "</td></tr>"
        + S.section("Tasks", listing + S.more(len(tasks) - cap, "see the attached files for the full list"), len(tasks))
        + S.footer(footer), title="QA Studio — " + kind)


def _tm_export_row(app, res):
    """Excel / PDF / JSON export buttons for the workload report — same
    save-dialog + status-notify pattern as regression.py's _export_row, minus
    Word (kept out to control scope; can be added the same way if wanted)."""
    def _notify(kind, text):
        app._tm_report_export_msg = (kind, text)
        app.ui_safe(lambda k=kind, t=text: (app._toast(t) if k == "ok" else app._err(t)))

    _fns = {"xlsx": _tm_export_xlsx, "pdf": _tm_export_pdf, "json": _tm_export_json}

    def _go(fmt):
        def _do(e):
            def _selected(dest):
                def work():
                    try:
                        path = _fns[fmt](app, res)
                        target = dest if dest.lower().endswith("." + fmt) else dest + "." + fmt
                        import shutil
                        if os.path.abspath(target) != os.path.abspath(path):
                            shutil.move(path, target)
                        path = target
                        try:
                            import platform_caps as _pc
                            if _pc.is_mobile():
                                app.ui_safe(lambda p=path, f=fmt: app._mobile_download_popup(
                                    p, strings.t("tm_export_ready_title", fmt=f.upper())))
                                _notify("ok", strings.t("tm_export_ready_dl", fmt=fmt.upper()))
                            else:
                                _pc.open_folder(os.path.dirname(path))
                                _notify("ok", strings.t("tm_saved", path=path))
                        except Exception:
                            _notify("ok", strings.t("tm_saved", path=path))
                    except ModuleNotFoundError as md:
                        _notify("err", strings.t("tm_missing_dep", name=md.name))
                    except Exception as ex:
                        _notify("err", strings.t("tm_export_failed", err=str(ex)[:160]))
                threading.Thread(target=work, daemon=True).start()

            image_assets.choose_save_path(
                app, strings.t("reg_save_dialog_title", what=strings.t("nav_task_manager")), _tm_stamp(app, res) + "." + fmt,
                [fmt], _selected,
                lambda: _notify("err", strings.t("file_picker_unavailable")))
        return _do

    def _btn(label, icon, color, fmt):
        return ft.OutlinedButton(
            content=ft.Row([ft.Icon(icon, size=17, color=color),
                           ft.Text(label, size=13.5, weight=ft.FontWeight.W_600, color=T.INK)],
                          spacing=8, tight=True),
            on_click=_go(fmt), height=44,
            style=ft.ButtonStyle(bgcolor={"": T.CARD}, side=ft.BorderSide(1, T.BORDER),
                                 shape=ft.RoundedRectangleBorder(radius=T.R),
                                 padding=ft.Padding.symmetric(horizontal=15, vertical=0)))

    import platform_caps as _pc_exp
    _row = [
        _btn("Excel", ft.Icons.TABLE_CHART, T.GREEN, "xlsx"),
        _btn("PDF", ft.Icons.PICTURE_AS_PDF, T.RED, "pdf"),
    ]
    # JSON excluded on mobile (no phone use case); desktop keeps it.
    if not _pc_exp.is_mobile():
        _row.append(_btn("JSON", ft.Icons.DATA_OBJECT, T.STORY, "json"))
    return ft.Row(_row, spacing=8, wrap=True)


def _tm_email(app, res):
    if getattr(app, "_tm_report_emailing", False):
        app._toast(strings.t("tm_already_sending"))
        return
    to = [a.strip() for a in re.split(r"[,\s;]+", (app._tm_report_email_to or "")) if a.strip()]
    if not to:
        app._err(strings.t("tm_enter_recipient"))
        return
    if not getattr(E, "GMAIL_APP_PASS", ""):
        app._err(strings.t("tm_set_gmail_pass"))
        return
    app._tm_report_email_to = ", ".join(to)
    app._tm_report_emailing = True
    app._toast(strings.t("tm_sending_report"))
    _b = getattr(app, "_tm_report_send_btn", None)
    if _b is not None:
        try:
            _b.disabled = True; _b.opacity = 0.55; _b.update()
        except Exception:
            pass

    def work():
        try:
            attach = []
            for fn in (_tm_export_xlsx, _tm_export_pdf):
                try:
                    attach.append(fn(app, res))
                except Exception:
                    pass
            subj = (f"Task Workload Report — {res.get('assignee_name') or res.get('assignee', '')} — "
                   f"{_tm_scope_label(res)}")
            ok, err = E.send_report(to, subj, _tm_report_html(app, res), attachments=attach)
            kind = "ok" if ok else "err"
            text = strings.t("tm_emailed_to", who=', '.join(to)) if ok else (err or strings.t("tm_email_failed"))
        except Exception as ex:
            kind, text = "err", strings.t("tm_email_failed_detail", err=str(ex)[:160])
        app._tm_report_emailing = False

        def _fin(k=kind, t=text):
            _b2 = getattr(app, "_tm_report_send_btn", None)
            if _b2 is not None:
                try:
                    _b2.disabled = False; _b2.opacity = 1.0; _b2.update()
                except Exception:
                    pass
            app._toast(t) if k == "ok" else app._err(t)
        app.ui_safe(_fin)
    threading.Thread(target=work, daemon=True).start()


def screen(app):
    _init(app)
    import regression as R
    from main import (card, outer_glow, sec_head, field_label, primary_btn, green_btn, hover_field,
                      searchable_dropdown)

    if not app.readonly and not (app.connected and app.project):
        return R.locked_state(
            app, strings.t("tm_title"),
            strings.t("tm_subtitle"),
            strings.t("tm_connect_first", store=backend_setup.story_store_label(app)),
            icon=ft.Icons.FACT_CHECK_OUTLINED)

    # Bumped on every FULL rebuild of this screen — captured below as
    # `_my_epoch` by _sync_report_dynamic/_sync_ct_dynamic. The real bug this
    # guards against: _load_iterations/_load_members/_load_stories (right
    # below) and _set_iteration (switching sprint) all trigger a full
    # app.render() independently, on their own background thread's own
    # timeline — completely unrelated to whatever Calculate is doing. If one
    # of those fires WHILE a Calculate fetch from THIS screen() call is still
    # in flight (very likely right after switching sprints, since that
    # restarts _load_stories, which is exactly what a user is likely to do
    # right before clicking Calculate again), the fetch's completion later
    # calls ITS on_update closure (_sync_report_dynamic), which was captured
    # back when THIS screen() ran — but by then a NEWER screen() call has
    # replaced the whole page, so that closure's cell is a dead, detached
    # Container. cell.update() on it silently no-ops (caught by the bare
    # except in the sync functions below), so the fetch's busy=False/result
    # never reaches the CURRENTLY VISIBLE cell — which is stuck showing
    # whatever it looked like at that last real render (a disabled
    # "Calculating…" button), forever, with no exception ever logged
    # anywhere. Checking the epoch lets a stale closure detect this and fall
    # back to a fresh app.render() instead of touching the dead cell.
    app._tm_screen_epoch = getattr(app, "_tm_screen_epoch", 0) + 1
    _my_epoch = app._tm_screen_epoch

    # A true Viewer (readonly) gets a genuinely inert screen, not just a
    # blocked Calculate/Create-tasks click at the end — every interactive
    # input (sprint/date pickers, the scope toggle, both "assign to"
    # dropdowns, the story picker, and every per-story task field) is
    # disabled too, so there's nothing to click that LOOKS editable but
    # silently goes nowhere. `_calc_report`/`_create_tasks` still check this
    # themselves as a second line of defense (in case a click reaches them
    # some other way), but the fields shouldn't invite the click in the
    # first place.
    _ro = getattr(app, "readonly", False)

    # Jira's own way of working (sub-tasks with a work type and any field, updating
    # a task from the report) shows only when the connected backend offers it, so
    # Azure and TestRail-only stay exactly as they were.
    try:
        _can_edit_subtasks = backend_setup.get_backend(app).supports("edit_subtasks")
    except Exception:
        _can_edit_subtasks = False

    # EVERYTHING loaded here — sprints, members, work types, stories, the
    # selection — belongs to ONE backend+project. Several caches had no project
    # key (`_members_cache` refetched only when None; iterations/worktypes keyed
    # only by project name), so after a backend switch the "Assigned to" picker
    # kept the OLD backend's people and the sprint list went stale. Invalidate
    # them all when the active backend or project changes, forcing a clean
    # refetch for the new connection.
    _ct_proj_key = f"{backend_setup.active(getattr(app, 'creds', {}) or {})}:{app.project}"
    if getattr(app, "_tm_ct_project", None) != _ct_proj_key:
        app._tm_ct_project = _ct_proj_key
        app._tm_ct_selected = []
        app._tm_ct_rows = {}
        app._tm_ct_result = None
        app._tm_ct_msg = None
        # The old tracker's people and report don't fit the new one's columns.
        app._tm_ct_user = app._tm_report_user = ""
        app._tm_report_result = app._tm_report_msg = None
        app._tm_report_busy = False
        app._tm_report_gen = getattr(app, "_tm_report_gen", 0) + 1
        # per-backend member/sprint/work-type caches → force a refetch
        app._members_cache = None
        app._members_loading = False
        app._tm_members_full = []
        app._tm_worktypes = []
        app._tm_worktypes_for = None
        app._tm_createschema = {}
        app._tm_iterations = []
        app._tm_iter_for = None
        app._tm_iteration = ""
        app._tm_ct_stories = []
        app._tm_ct_stories_for = None

    _load_iterations(app)
    _load_members(app)
    _load_stories(app)
    if _can_edit_subtasks:
        _load_worktypes(app)

    members = getattr(app, "_members_cache", None) or []

    def _member_opts():
        # A FRESH list of DropdownOption instances every call — these two
        # dropdowns (report_user_dd, ct_user_dd) must never share the same
        # control objects. A single shared list rendered fine with plain
        # ft.Dropdown, but silently broke Section 2 once ct_user_dd switched
        # to searchable_dropdown (editable=True/enable_filter=True): Flet
        # parents each option control once, so re-parenting the same
        # instances under a second Dropdown left that second control (and
        # everything built after it) failing to render — the exact grey/
        # blank "Create child tasks" card seen live. Rebuilding the options
        # per-dropdown is the fix.
        if _can_edit_subtasks:
            # By account id: Jira hides most people's email, and they were missing here.
            return [ft.DropdownOption(key=m["id"], text=m["name"]) for m in sorted(
                getattr(app, "_tm_members_full", None) or [], key=lambda m: m["name"].lower())]
        return [ft.DropdownOption(key=m["email"], text=m["name"]) for m in members]

    iter_options = [ft.DropdownOption(key=it["path"],
                                      text=(it.get("label") or _sprint_num(it["name"]) or it["name"]))
                    for it in app._tm_iterations]

    # ── Section 1: Sprint/Date-range scope + workload report, merged into one
    # card. Previously two separate cards (a "Sprint" picker card and a
    # "Task workload report" card below it) — merged per the user's request,
    # since they're really one decision ("what period, who, then Calculate"),
    # not two. Rebuilt in place via _report_dynamic_cell/_sync_report_dynamic
    # (same technique as Section 2's _ct_dynamic_cell below) instead of a
    # full app.render() on every toggle flip / date pick / Assigned-to pick /
    # Calculate click — this was the single biggest source of whole-screen
    # re-renders on this screen.
    def _set_iteration(e):
        app._tm_iteration = e.control.value or ""
        app._tm_ct_selected = []
        app._tm_ct_rows = {}
        app._tm_report_result = None
        app._tm_report_msg = None
        app._tm_ct_result = None
        app._tm_ct_msg = None
        # A sprint change reshapes BOTH sections (report reset, story-list
        # reload, bulk-create reset) and the story reload only happens on
        # screen()'s top-level path — a full render is genuinely needed here
        # (an in-place refresh left the story picker stale). The scroll jump on
        # a sprint switch is accepted; the frequent interactions (Create, add
        # field, work type) stay in-place.
        app.render()

    # ── Sprint vs. Date range — an explicit toggle, not "fill in whichever".
    # Calculate is scoped by exactly one of these at a time, picked via
    # _tm_scope_mode ("sprint"|"dates"); the inactive side keeps its state
    # (switching back and forth never loses what was typed/picked into it),
    # it's just fully INTERACTIVE-DISABLED — not merely dimmed — while it's
    # not the active mode, at the user's explicit request. This does mean
    # Section 2's bulk task creation (which has no date-range equivalent and
    # always needs a sprint) can only be pointed at whatever sprint was last
    # picked while in "Sprint" mode: if that field is currently disabled
    # (i.e. "Date range" is active) and no sprint has ever been picked,
    # Section 2 has nothing to load stories from until the toggle is flipped
    # back to "Sprint" and one is chosen. Accepted trade-off — flipping the
    # toggle never clears the underlying value, so this is a one-time
    # "switch back to pick a sprint" step, not a dead end.
    def _set_scope_mode(mode):
        def _h(e):
            app._tm_scope_mode = mode
            _sync_report_dynamic()
            # Section 2's locked/unlocked state depends on this same toggle
            # (see _build_ct_section below) — without this call it only ever
            # picks up the flip the next time something ELSE happens to force
            # a full app.render() (e.g. switching sprints), which from the
            # toggle alone looked like clicking it "did nothing" to Section 2.
            _sync_ct_section()
        return _h

    def _set_start_date(v):
        app._tm_start_date = v

    def _set_end_date(v):
        app._tm_end_date = v

    def _clear_dates(e):
        # The date fields (via _date_field's ft.DatePicker) can only be SET,
        # never unset, by picking a day — there was no way to get back to
        # "no date range" once one was touched. Gives explicit control back
        # for anyone who wants the fields visibly empty again.
        app._tm_start_date = ""
        app._tm_end_date = ""
        _sync_dates()

    def _sync_dates():
        _sync_report_dynamic()

    def _build_dates_row(disabled):
        start = (app._tm_start_date or "").strip()
        end = (app._tm_end_date or "").strip()
        has_dates = bool(start or end)
        invalid_range = bool(start and end and end < start)

        # Clear now sits INLINE with the two date boxes (bottom-aligned to
        # them via vertical_alignment=END) instead of living in a header row
        # above them — reads as "part of the input", not a separate action
        # bar. Icon-only (a tooltip covers the label) so it doesn't crowd
        # two 150px-wide boxes.
        clear_btn = ft.IconButton(
            icon=ft.Icons.CLOSE_ROUNDED, icon_size=16, icon_color=T.INK_3,
            tooltip=strings.t("tm_tip_clear_dates"), on_click=_clear_dates,
            width=40, height=40,
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=T.R),
                bgcolor={"": T.CARD_2}, side=ft.BorderSide(1, T.BORDER)))

        _sd_field = _date_field(app, strings.t("tm_start_date"), app._tm_start_date, _set_start_date,
                                on_after=_sync_dates, disabled=disabled)
        _ed_field = _date_field(app, strings.t("tm_end_date"), app._tm_end_date, _set_end_date,
                                on_after=_sync_dates, disabled=disabled, min_date=(start or None))
        import platform_caps as _pc_tm
        if _pc_tm.is_mobile():
            # Each date box is a fixed 150px (_date_field's own width) — two
            # of them plus the 40px clear button (150+150+40+spacing ≈ 380px)
            # left no margin at all against a ~390px phone once this card's
            # own padding is subtracted, so End date (last in the Row, no
            # wrap) rendered fully or partly off-screen — reported live as
            # "end date not displays". Wrap instead of a single unwrapping
            # Row so End date (and the clear button) drop to a second line
            # rather than being clipped.
            fields_row = ft.Row(
                [_sd_field, _ed_field] + ([clear_btn] if (has_dates and not disabled) else []),
                spacing=10, run_spacing=10, wrap=True,
                vertical_alignment=ft.CrossAxisAlignment.END)
        else:
            fields_row = ft.Row(
                [_sd_field, _ed_field] + ([clear_btn] if (has_dates and not disabled) else []),
                spacing=10, vertical_alignment=ft.CrossAxisAlignment.END)

        parts = [
            ft.Text(strings.t("tm_date_range"), size=12, weight=ft.FontWeight.BOLD,
                   color=(T.INK_3 if disabled else T.INK_2)),
            ft.Container(height=8),
            fields_row,
        ]
        if invalid_range and not disabled:
            parts.append(ft.Container(height=6))
            parts.append(ft.Row([
                ft.Icon(ft.Icons.ERROR_OUTLINE, size=13, color=T.RED),
                ft.Text(strings.t("tm_end_after_start"),
                       size=11, color=T.RED),
            ], spacing=6))
        return ft.Column(parts, spacing=0)

    def _set_report_user(e):
        app._tm_report_user = e.control.value or ""
        _sync_report_dynamic()

    _report_dynamic_cell = [None]

    def _build_report_dynamic():
        mode = getattr(app, "_tm_scope_mode", "sprint")
        sprint_active = (mode != "dates")

        # Setup screen's segmented-toggle look (main.py's _tool_segment /
        # _lang_segment) — a soft-violet fill + violet border + faint glow
        # on the selected side, not a solid-fill pill — reused here so this
        # toggle matches the one visual language every other multi-option
        # switch in the app already uses.
        def _scope_seg(label, icon, key):
            active = (mode == key)
            c = ft.Container(
                ft.Row([ft.Icon(icon, size=15,
                               color=(T.VIOLET_INK if active else T.INK_2)),
                       ft.Text(label, size=12.5, weight=ft.FontWeight.BOLD,
                              color=(T.VIOLET_INK if active else T.INK_2))],
                      spacing=7, alignment=ft.MainAxisAlignment.CENTER, tight=True),
                expand=True, height=40, alignment=ft.Alignment.CENTER,
                padding=ft.Padding.symmetric(horizontal=9),
                bgcolor=(T.VIOLET_SOFT if active else None), border_radius=T.R_SM,
                border=ft.Border.all(1, T.VIOLET if active else ft.Colors.TRANSPARENT),
                animate=140,
                shadow=(outer_glow(10, 0.30) if active else None),
                opacity=(0.55 if _ro else 1.0),
                on_click=(None if _ro else _set_scope_mode(key)))
            if not active and not _ro:
                def _h(e, _c=c):
                    try:
                        _c.bgcolor = (T.HOVER
                                      if e.data in (True, "true", "True") else None)
                        _c.update()
                    except Exception:
                        pass
                c.on_hover = _h
            return c

        scope_toggle = ft.Container(
            ft.Row([_scope_seg(strings.t("tm_sprint"), ft.Icons.VIEW_WEEK_OUTLINED, "sprint"),
                   _scope_seg(strings.t("tm_date_range"), ft.Icons.DATE_RANGE_OUTLINED, "dates")],
                  spacing=4),
            padding=4, bgcolor=T.CARD_2, border_radius=T.R,
            border=ft.Border.all(1, T.BORDER_2))

        # Built FRESH every rebuild (own options list, own instance) — same
        # rule as report_user_dd/ct_user_dd elsewhere in this file: never
        # reuse a control instance across a cell's rebuilds. `disabled` is
        # now unconditional on the toggle's mode (not just dimmed) — picking
        # a sprint is simply not possible while "Date range" is active.
        iter_dd = ft.Dropdown(
            value=app._tm_iteration or None, options=iter_options,
            hint_text=(strings.t("tm_loading_sprints") if app._tm_iter_loading else strings.t("tm_select_sprint")),
            text_size=13, border_color=T.BORDER, focused_border_color=T.VIOLET,
            border_radius=T.R, content_padding=ft.Padding.symmetric(vertical=8, horizontal=10),
            on_select=_set_iteration,
            disabled=(app._tm_iter_loading or not sprint_active or _ro))

        scope_row = ft.Row([
            ft.Column([field_label(strings.t("tm_sprint"), req=True), hover_field(iter_dd)],
                     spacing=6, expand=True,
                     opacity=(1.0 if (sprint_active and not _ro) else 0.45)),
            ft.Column([_build_dates_row(disabled=(sprint_active or _ro))],
                     spacing=0, expand=True),
        ], spacing=20, vertical_alignment=ft.CrossAxisAlignment.START)

        # Built FRESH every rebuild (own option list via _member_opts(), own
        # control instance) — never reused across rebuilds. Reusing the same
        # Dropdown/option instances across repeated re-parenting is exactly
        # what silently broke Section 2 earlier this session; building fresh
        # every time is the proven-safe pattern here.
        report_user_dd = searchable_dropdown(
            value=app._tm_report_user or None, options=_member_opts(),
            hint_text=strings.t("tm_search_person"), text_size=13, border_color=T.BORDER,
            focused_border_color=T.VIOLET, border_radius=T.R,
            content_padding=ft.Padding.symmetric(vertical=8, horizontal=10),
            on_select=_set_report_user, disabled=_ro)

        it = app._tm_iteration
        start = (app._tm_start_date or "").strip()
        end = (app._tm_end_date or "").strip()
        use_dates = (mode == "dates")
        scope_ok = (bool(it) if not use_dates
                   else bool(start and end and end >= start))
        _can_calc = (scope_ok and bool(app._tm_report_user)
                    and not app._tm_report_busy and not _ro)
        calc_btn = primary_btn(
            strings.t("tm_calculating") if app._tm_report_busy else strings.t("tm_calculate"),
            icon=ft.Icons.CALCULATE_OUTLINED,
            on_click=((lambda e: _calc_report(app, on_update=_sync_report_dynamic))
                     if _can_calc else None))
        try:
            calc_btn.opacity = 1.0 if _can_calc else 0.45
        except Exception:
            pass

        parts = [card(ft.Column([
            sec_head("1", strings.t("tm_sec_report")),
            ft.Container(height=14),
            scope_toggle,
            ft.Container(height=16),
            scope_row,
            ft.Container(height=1, bgcolor=T.BORDER_2,
                        margin=ft.Margin.symmetric(vertical=18)),
            ft.Column([field_label(strings.t("tm_assigned_to"), req=True), hover_field(report_user_dd)],
                      spacing=6),
            ft.Container(height=14),
            calc_btn,
        ], spacing=0))]

        banner = _status_banner(app._tm_report_msg, app._tm_report_busy)
        if banner:
            parts.append(banner)

        res = app._tm_report_result
        if res and res.get("count", 0) > 0:
            def _recalc_totals():
                # Recomputed from the LOCAL task list, not re-fetched from
                # Azure — mirrors the Sprint Summary modal's own inline
                # _delete_story (modals.py): every downstream reader of `res`
                # (the KPI tiles below, the 170h/month benchmark, and every
                # export/email builder — they all just call res.get(...) at
                # click-time) sees the updated numbers for free once these
                # three keys are mutated in place, no separate "recalc" logic
                # needed anywhere else.
                backend_setup.with_task_totals(res)

            def _delete_task(tid):
                def _do():
                    res["tasks"] = [t for t in res["tasks"] if t["id"] != tid]
                    _recalc_totals()
                    app.render()
                    try:
                        app._toast(strings.t("tm_removed_task", id=tid))
                    except Exception:
                        pass
                def _d(e):
                    if _ro:
                        return app._toast(strings.t("tm_readonly_modify"))
                    app._confirm(
                        strings.t("tm_confirm_remove_title"),
                        strings.t("tm_confirm_remove_body", id=tid, store=backend_setup.story_store_label(app)),
                        _do, yes_label=strings.t("tm_remove"))
                return _d

            jira = _is_jira(res)

            def _update_task(t):
                def _done(new, whole):
                    if app._tm_report_result is not res:
                        return app._toast(strings.t("tm_upd_saved", id=t["id"]))
                    moved = new["assignee_id"] != t["assignee_id"]
                    res["tasks"] = [x if x["id"] != t["id"] else new for x in res["tasks"]
                                    if x["id"] != t["id"] or not moved]
                    _recalc_totals()
                    if app._tm_report_msg and _has_hours(res):
                        app._tm_report_msg = None
                    _sync_report_dynamic()
                    if whole:
                        app._toast(strings.t("tm_upd_moved" if moved else "tm_upd_saved", id=t["id"]))
                return lambda e: task_update_ui.open_update(app, t, app._tm_members_full, _done)

            def _num(value):
                return ft.Text(f"{value:g}", size=12.5, color=T.INK, width=72, text_align=ft.TextAlign.RIGHT)

            def _jira_row(t):
                """Key, summary with its type and parent under it, status, priority, due date, hours."""
                tone = {"done": T.GREEN, "wip": T.VIOLET_INK}.get(t["state_kind"], T.INK_2)
                under = " · ".join(x for x in (t["type"], _parent_name(t)) if x)
                return [
                    R._id_link(app, t["id"], tooltip=strings.t("tm_tip_open_task", id=t["id"], store="Jira"),
                               color=T.VIOLET_INK, weight=ft.FontWeight.BOLD, width=96, font_family=T.F_MONO, size=12.5),
                    ft.Column([ft.Text(t["title"] or "—", size=12.5, color=T.INK, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                               ft.Text(under, size=11, color=T.INK_3, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)],
                              spacing=1, tight=True, expand=(None if _task_w else True), width=_task_w),
                    ft.Text(t["state"], size=12, color=tone, weight=ft.FontWeight.W_600, width=110, max_lines=2,
                            overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(t["priority"] or "—", size=12, color=T.INK_2, width=76, max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(t["due"] or "—", size=12, color=T.INK_2, width=80),
                    _num(t["original_estimate"]), _num(t["completed_work"]), _num(t["remaining_work"]),
                    ft.IconButton(icon=ft.Icons.EDIT_OUTLINED, icon_size=18, icon_color=T.VIOLET_INK,
                                  tooltip=strings.t("tm_tip_update", id=t["id"]), disabled=_ro, on_click=_update_task(t),
                                  width=34, height=34, style=ft.ButtonStyle(
                                      padding=ft.Padding.all(0), shape=ft.RoundedRectangleBorder(radius=8))),
                ]

            # TASK column: expand=True on desktop (fills the wide window), a
            # FIXED width on mobile so it doesn't collapse to 0 inside the
            # horizontal-scroll wrapper below (which is what char-wrapped the
            # "TASK" header to "T/A/S/K"). Header uses the same width.
            import platform_caps as _pc_tm
            _task_w = 220 if _pc_tm.is_mobile() else None
            rows = [ft.Container(
                ft.Row((_jira_row(t) if jira else [
                    R._id_link(app, t["id"], tooltip=strings.t("tm_tip_open_task", id=t['id'], store="Azure DevOps"),
                              color=T.VIOLET_INK, weight=ft.FontWeight.BOLD,
                              width=70, font_family=T.F_MONO, size=12.5),
                    ft.Text(t["title"] or "—", size=12.5, color=T.INK,
                           expand=(None if _task_w else True), width=_task_w,
                           max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(t.get("parent_title") or "—", size=12, color=T.INK_3, width=180,
                           max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(t["state"], size=12, color=T.INK_2, width=90),
                    ft.Text(f"{t['original_estimate']:g}", size=12.5, color=T.INK, width=90,
                           text_align=ft.TextAlign.RIGHT),
                    ft.Text(f"{t['completed_work']:g}", size=12.5, color=T.INK, width=90,
                           text_align=ft.TextAlign.RIGHT)]) + [
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE, icon_size=18, icon_color=T.RED,
                        tooltip=strings.t("tm_tip_remove_report"), disabled=_ro,
                        on_click=_delete_task(t["id"]),
                        width=34, height=34,
                        style=ft.ButtonStyle(padding=ft.Padding.all(0),
                                             shape=ft.RoundedRectangleBorder(radius=8))),
                ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(vertical=9, horizontal=12),
                bgcolor=(T.CARD if i % 2 == 0 else T.CARD_2),
                border=ft.Border.only(bottom=ft.BorderSide(1, T.BORDER_2)))
                for i, t in enumerate(res["tasks"])]
            hdr = ft.Container(
                ft.Row([
                    ft.Text(strings.t("tm_col_id"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_2, width=70),
                    ft.Text(strings.t("tm_col_task"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_2,
                           expand=(None if _task_w else True), width=_task_w),
                    ft.Text(strings.t("tm_col_story"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_2, width=180),
                    ft.Text(strings.t("tm_col_state"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_2, width=90),
                    ft.Text(strings.t("tm_col_orig_est"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_2,
                           width=90, text_align=ft.TextAlign.RIGHT),
                    ft.Text(strings.t("tm_col_completed"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_2,
                           width=90, text_align=ft.TextAlign.RIGHT),
                    ft.Container(width=34),
                ], spacing=10),
                padding=ft.Padding.symmetric(vertical=11, horizontal=12),
                bgcolor=T.CARD_2, border=ft.Border.only(bottom=ft.BorderSide(1, T.BORDER)))
            if jira:
                def _head(key, width, right=False):
                    return ft.Text(strings.t(key), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_2, width=width,
                                   expand=(True if width is None else None),
                                   text_align=(ft.TextAlign.RIGHT if right else None))
                hdr.content = ft.Row([
                    _head("tm_col_id", 96), _head("tm_col_task", _task_w), _head("tm_col_status", 110),
                    _head("tm_col_priority", 76), _head("tm_col_due", 80), _head("tm_col_est", 72, True),
                    _head("tm_col_logged", 72, True), _head("tm_col_remaining", 72, True),
                    ft.Container(width=34), ft.Container(width=34)], spacing=10)
            est_total = res["total_original_estimate"]
            comp_total = res["total_completed_work"]
            pct = (comp_total / est_total) if est_total > 0 else (1.0 if comp_total > 0 else 0.0)
            # Completed Work can genuinely run past Original Estimate — people
            # log more actual hours than they first estimated all the time —
            # so `pct` itself is left uncapped (it still drives the GREEN
            # "done" color via `pct >= 1` below). But the DISPLAYED percentage
            # is capped at 100: a progress readout showing "102% complete"
            # reads as a bug even when the ratio behind it is real. The
            # overrun itself isn't hidden, just shown separately below.
            pct_disp = min(100, round(pct * 100))
            over_by = max(0.0, comp_total - est_total)
            remaining = max(0.0, est_total - comp_total)
            if jira:
                # Jira keeps its own "remaining", which people correct as they work.
                remaining = res["total_remaining_work"]
                finished = sum(t["state_kind"] == "done" for t in res["tasks"])
                whole = comp_total + remaining
                pct = comp_total / whole if whole else finished / res["count"]
                pct_disp = int(pct * 100)           # 100 only when nothing is left
                over_by = max(0.0, comp_total - est_total) if est_total else 0.0

            # 170h/month benchmark — a SEPARATE "remaining" figure from the
            # one above (never replaces it): how many hours are left before
            # this person hits a normal month's workload, prorated over
            # whichever period THIS result actually covers. Uses the period
            # the result was calculated for, not necessarily whatever the
            # toggle/dropdown/date fields show live right now (those could
            # have moved on since — same trust-the-result convention est_total/
            # comp_total above already follow).
            #
            # Date range mode ONLY. Sprints almost never line up with a
            # calendar month (two-week sprints are the norm, and even
            # "monthly" sprints rarely run exactly 30.44 days), so prorating
            # a 170h/MONTH benchmark over a sprint's own start/finish dates
            # produces a number that LOOKS precise but isn't a meaningful
            # comparison — it would never actually be accurate. The tile
            # (and its caption) is simply omitted in Sprint mode.
            if res.get("iteration"):
                bench_start = bench_end = None
            else:
                bench_start, bench_end = app._tm_start_date, app._tm_end_date
            bench_days = _tm_period_days(bench_start, bench_end)
            bench_hours = _tm_benchmark_hours(bench_days)
            # Rounded to whole hours for display — a benchmark this approximate
            # (170h/month is itself a round, average figure) showing 4+ decimal
            # places ("52.6189 h") read as false precision, not accuracy.
            bench_remaining = (round(max(0.0, bench_hours - comp_total))
                              if bench_hours is not None else None)
            bench_period_label = (
                f"{_tm_fmt_date(bench_start)} – {_tm_fmt_date(bench_end)} "
                f"· {bench_days} day{'s' if bench_days != 1 else ''}"
            ) if bench_days else None

            # KPI strip — same tile/gradient/shadow language as Sprint Plan's
            # _kpis() strip. IMPORTANT: no wrap=True here (unlike this file's
            # export-button Row, where it's safe) — _kpi_tile sets
            # expand=True on its Container, which Flet compiles to a Flutter
            # Expanded, and Expanded REQUIRES a Flex (plain Row/Column)
            # ancestor, not a Wrap. This exact combination crashed the client
            # earlier this session ("WrapParentData is not a subtype of
            # FlexParentData"); keep this Row wrap-free.
            _kpi_tiles = [
                R._kpi_tile(strings.t("tm_kpi_tasks"), str(res["count"])),
                R._kpi_tile(strings.t("tm_kpi_orig_est"), f"{est_total:g} h"),
                R._kpi_tile(strings.t("tm_kpi_logged" if jira else "tm_kpi_completed"), f"{comp_total:g} h", T.GREEN),
                R._kpi_tile(strings.t("tm_kpi_remaining"), f"{remaining:g} h"),
            ]
            if jira:
                _kpi_tiles.insert(1, R._kpi_tile(strings.t("tm_kpi_done"), str(finished)))
            if bench_remaining is not None:
                _kpi_tiles.append(R._kpi_tile(strings.t("tm_kpi_remaining_bench"), f"{bench_remaining:g} h"))
            # Responsive: equal-share on desktop; fixed-width wrapping tiles on
            # a phone (the plain expand Row char-wrapped every label). See
            # R.kpi_row.
            kpi_strip = R.kpi_row(_kpi_tiles, spacing=14)
            # Small caption naming exactly what period the 170h/month tile
            # above was prorated over — without this, "REMAINING (170H/MO)"
            # alone doesn't say whether that's this sprint, this week, or
            # this month, especially since it can differ from the sprint's
            # OWN dates shown nowhere else on this card.
            bench_caption = (
                ft.Container(
                    ft.Row([
                        ft.Icon(ft.Icons.CALENDAR_MONTH_OUTLINED, size=12.5, color=T.INK_3),
                        ft.Text(strings.t("tm_bench_caption", period=bench_period_label),
                               size=11, color=T.INK_3, weight=ft.FontWeight.W_600),
                    ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    margin=ft.Margin.only(top=10))
                if bench_period_label else ft.Container(height=0))
            progress = ft.Container(
                ft.Column([
                    ft.Row([
                        ft.Text(strings.t("tm_progress"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3,
                               expand=True),
                        ft.Text(
                            strings.t("tm_pct_complete", pct=pct_disp) + (strings.t("tm_over_estimate", h=f"{over_by:g}")
                                                       if over_by > 0 else ""),
                            size=12, weight=ft.FontWeight.BOLD,
                            color=(T.GREEN if pct >= 1 else T.VIOLET_INK)),
                    ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.Container(height=8),
                    R._bar(min(1.0, pct), (T.GREEN if pct >= 1 else T.VIOLET), 8),
                ], spacing=0),
                padding=14, bgcolor=T.CARD, border=ft.Border.all(1, T.BORDER_2),
                border_radius=T.R, margin=ft.Margin.only(top=14))
            parts.append(ft.Container(ft.Column([kpi_strip, bench_caption, progress], spacing=0),
                                      margin=ft.Margin.only(top=14)))
            # Column widths: 70 + TASK(220) + 180 + 90 + 90 + 90 + 34, plus
            # 6×10 spacing + 2×12 padding ≈ 838. On mobile the whole table
            # scrolls sideways at that width so no column is crushed.
            _rows_col = ft.Column(rows, spacing=0, scroll=ft.ScrollMode.AUTO,
                                  height=min(360, 54 * len(rows) + 4 if jira else 48 * len(rows) + 20))
            parts.append(ft.Container(
                R.hscroll_table(hdr, _rows_col, 1010 if jira else 838),
                margin=ft.Margin.only(top=14), border=ft.Border.all(1, T.BORDER),
                border_radius=T.R, clip_behavior=ft.ClipBehavior.ANTI_ALIAS))

            # Export (Excel / PDF / JSON) + email — same pattern as Sprint Plan.
            parts.append(ft.Container(
                ft.Column([
                    ft.Text(strings.t("tm_export"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
                    ft.Container(height=8),
                    _tm_export_row(app, res),
                ], spacing=0), margin=ft.Margin.only(top=16)))

            def _email(e, _res=res):
                _tm_email(app, _res)

            app._tm_report_send_btn = green_btn(strings.t("tm_email_report"), icon=ft.Icons.SEND,
                                                on_click=_email)
            email_picker = R.email_recipient_picker(
                app, "_tm_report_email_to", is_open_key="_tm_report_email_open",
                sync_key="tm_report_emails", trailing=app._tm_report_send_btn)
            parts.append(ft.Container(
                ft.Column([
                    ft.Text(strings.t("tm_email_hdr"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
                    ft.Container(height=8),
                    email_picker,
                ], spacing=0), margin=ft.Margin.only(top=16)))

        return ft.Column(parts, spacing=0)

    def _sync_report_dynamic():
        if getattr(app, "_tm_screen_epoch", 0) != _my_epoch:
            # A newer screen() call has already replaced the page since this
            # closure was captured (e.g. _load_stories finished mid-Calculate
            # right after switching sprints) — _report_dynamic_cell[0] here
            # is a dead Container no longer attached to the live page.
            # Updating it would silently no-op below; only a fresh render
            # can actually show the current state now.
            app.render()
            return
        cell = _report_dynamic_cell[0]
        if cell is None:
            return
        try:
            cell.content = _build_report_dynamic()
            cell.update()
        except Exception:
            pass

    report_dynamic = ft.Container(_build_report_dynamic())
    _report_dynamic_cell[0] = report_dynamic
    report_body = [report_dynamic]

    # ── Section 2: bulk child-task creation ────────────────────────────────
    _ct_dynamic_cell = [None]   # rebuilt-in-place: title rows + Create button
    # Stable per-(sid,idx) containers so ADDING a field appends in place instead
    # of rebuilding the row — recreating sibling controls is what wiped a value
    # you'd just typed. Repointed on every full rebuild to the latest instances.
    _ct_fields_cols = {}
    _ct_chips_rows = {}

    # ── Non-Azure INLINE sub-task create (work type + summary + fillable
    #    fields, all beneath the row — no modal). Values live in the row dict
    #    (row["fields"]) so an in-place _sync_ct_dynamic() rebuild never wipes
    #    what was typed — the bug that made added fields feel "not fillable".
    _CT_ARRAY_OK = {"string", "option", "version", "component", "user"}

    def _ct_renderable(spec):
        t = spec.get("type")
        if t in ("string", "number", "date", "datetime", "user", "option", "priority"):
            return True
        if t == "array" and spec.get("items") in _CT_ARRAY_OK:
            return True
        return False

    def _ct_schema_for(row):
        return (getattr(app, "_tm_createschema", None) or {}).get(row.get("type_id") or "", [])

    def _ct_row(sid, idx):
        r = app._tm_ct_rows.get(sid) or []
        return r[idx] if idx < len(r) else None

    def _set_ct_summary(sid, idx):
        def _h(e):
            row = _ct_row(sid, idx)
            if row is not None:
                row["summary"] = e.control.value
        return _h

    def _set_ct_field(sid, idx, fid):
        def _h(v_or_e):
            row = _ct_row(sid, idx)
            if row is None:
                return
            val = v_or_e if isinstance(v_or_e, str) else v_or_e.control.value
            row.setdefault("fields", {})[fid] = val
        return _h

    def _set_ct_worktype(sid, idx):
        def _h(e):
            row = _ct_row(sid, idx)
            if row is not None:
                row["type_id"] = e.control.value or ""
                row["fields"] = {}       # fields are per work type — reset
                row["shown"] = []
            _sync_ct_dynamic()
        return _h

    _CT_SKIP_FIELDS = {"summary", "issuetype", "parent", "project"}

    def _ct_spec(row, fid):
        return next((s for s in _ct_schema_for(row) if s.get("id") == fid), None)

    def _add_ct_field(sid, idx, fid):
        # APPEND the new field IN PLACE (never rebuild the row) so sibling
        # controls — and whatever you'd just typed into them — are untouched.
        # Triggered from a TextButton, not a dropdown, so no mid-event rebuild.
        def _h(e):
            row = _ct_row(sid, idx)
            if row is None or fid in row.get("shown", []):
                return
            row.setdefault("shown", []).append(fid)
            row.setdefault("fields", {}).setdefault(fid, "")
            spec = _ct_spec(row, fid)
            col = _ct_fields_cols.get((sid, idx))
            chips = _ct_chips_rows.get((sid, idx))
            if col is not None and spec is not None:
                col.controls.append(_ct_field_block(sid, idx, spec))
                if chips is not None:
                    chips.controls = _ct_chips(sid, idx)
                try:
                    col.update()
                    if chips is not None:
                        chips.update()
                except Exception:
                    _sync_ct_dynamic()
            else:
                _sync_ct_dynamic()
        return _h

    def _remove_ct_field(sid, idx, fid):
        def _h(e):
            row = _ct_row(sid, idx)
            if row is None:
                return
            if fid in row.get("shown", []):
                row["shown"].remove(fid)
            row.get("fields", {}).pop(fid, None)
            col = _ct_fields_cols.get((sid, idx))
            chips = _ct_chips_rows.get((sid, idx))
            if col is not None:
                col.controls = [_ct_field_block(sid, idx, _ct_spec(row, f))
                                for f in row.get("shown", []) if _ct_spec(row, f)]
                if chips is not None:
                    chips.controls = _ct_chips(sid, idx)
                try:
                    col.update()
                    if chips is not None:
                        chips.update()
                except Exception:
                    _sync_ct_dynamic()
            else:
                _sync_ct_dynamic()
        return _h

    def _ct_field_control(sid, idx, spec):
        row = _ct_row(sid, idx) or {}
        fid = spec["id"]
        cur = (row.get("fields") or {}).get(fid, "")
        t, items = spec.get("type"), spec.get("items")
        name = (spec.get("name") or fid)
        allowed = spec.get("allowed") or []
        h = _set_ct_field(sid, idx, fid)
        pad = ft.Padding.symmetric(vertical=8, horizontal=10)

        def _mk_dd(opts, val, hint):
            d = ft.Dropdown(options=opts, value=(val or None), hint_text=hint, text_size=12.5,
                            dense=True, border_color=T.BORDER, focused_border_color=T.VIOLET,
                            border_radius=T.R, disabled=_ro, content_padding=pad)
            d.on_select = h             # a Dropdown has no on_change: the value was never kept
            return d

        def _mk_tf(hint, numeric=False, multiline=False):
            return ft.TextField(
                value=cur, on_change=h, hint_text=hint, multiline=multiline,
                min_lines=1, max_lines=(4 if multiline else 1),
                keyboard_type=(ft.KeyboardType.NUMBER if numeric else ft.KeyboardType.TEXT),
                text_size=12.5, dense=True, border_color=T.BORDER,
                focused_border_color=T.VIOLET, border_radius=T.R, disabled=_ro,
                content_padding=pad)

        if t == "user":
            opts = [ft.DropdownOption(key=m["id"], text=m["name"])
                    for m in (getattr(app, "_tm_members_full", None) or [])]
            return _mk_dd(opts, cur, strings.t("tm_select_person"))
        if t in ("option", "priority") or (t == "array" and items in ("option", "version", "component")):
            first = (cur.split(",")[0] if isinstance(cur, str) and cur else cur) or None
            return _mk_dd([ft.DropdownOption(key=a["id"], text=a["label"]) for a in allowed],
                          first, f"Select {name.lower()}")
        if t == "number":
            return _mk_tf(strings.t("tm_hint_number"), numeric=True)
        if t == "date":
            # Native calendar picker — respects the date type. on_after rebuilds
            # the section in place (shows the picked date) without a full render.
            return _date_field(app, "", cur, h, on_after=_sync_ct_dynamic, disabled=_ro)
        if t == "datetime":
            # Datetime — clear ISO-ish placeholder; backend fills the time to
            # midnight if only a date is given, and appends the offset.
            return _mk_tf(strings.t("tm_hint_datetime"))
        if t == "array" and items == "string":
            return _mk_tf(strings.t("tm_hint_csv"))
        if fid == "description":
            return _mk_tf(strings.t("tm_hint_describe"), multiline=True)
        if fid == "environment":
            return _mk_tf(strings.t("tm_hint_environment"), multiline=True)
        return _mk_tf(f"Enter {name.lower()}")

    def _ct_field_block(sid, idx, spec):
        """One labelled, removable field control — the unit the add/remove
        handlers append/drop in place."""
        fid = spec["id"]
        req = spec.get("required")
        return ft.Container(
            ft.Row([
                ft.Container(
                    ft.Column([
                        ft.Text((spec.get("name") or fid) + (" *" if req else ""),
                                size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_2),
                        _ct_field_control(sid, idx, spec),
                    ], spacing=4, tight=True), expand=True),
                ft.IconButton(ft.Icons.CLOSE_ROUNDED, icon_size=14, icon_color=T.INK_3,
                              tooltip=strings.t("tm_tip_remove_field"), disabled=_ro, width=28, height=28,
                              on_click=(None if _ro else _remove_ct_field(sid, idx, fid))),
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.START),
            padding=ft.Padding.symmetric(vertical=6, horizontal=10),
            margin=ft.Margin.only(bottom=6), bgcolor=T.CARD,
            border=ft.Border.all(1, T.BORDER_2), border_radius=T.R)

    def _ct_chips(sid, idx):
        """The 'Add a field' chip buttons for the fields not yet shown."""
        row = _ct_row(sid, idx) or {}
        schema = _ct_schema_for(row)
        shown = row.get("shown", []) or []
        specs = [s for s in schema
                 if _ct_renderable(s) and s["id"] not in shown and s["id"] not in _CT_SKIP_FIELDS]
        if not specs or _ro:
            return [ft.Text((strings.t("tm_pick_worktype") if not schema
                             else strings.t("tm_all_fields_added")),
                            size=11, color=T.INK_3)]
        return [ft.TextButton(
                    content=ft.Row([ft.Icon(ft.Icons.ADD, size=13, color=T.VIOLET_INK),
                                    ft.Text(s.get("name") or s["id"], size=11.5,
                                            color=T.VIOLET_INK)], spacing=3, tight=True),
                    on_click=_add_ct_field(sid, idx, s["id"]))
                for s in specs]

    def _build_subtask_create_row(sid, idx, row, rows):
        pad = ft.Padding.symmetric(vertical=8, horizontal=10)
        lead = (R._id_link(app, sid, color=T.VIOLET_INK, weight=ft.FontWeight.BOLD,
                           width=70, font_family=T.F_MONO, size=12)
                if idx == 0 else
                ft.Text(f"#{idx + 1}", size=11.5, color=T.INK_3, width=70,
                        font_family=T.F_MONO, text_align=ft.TextAlign.CENTER))
        remove_btn = (ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, icon_size=15,
                                    icon_color=T.INK_3, tooltip=strings.t("tm_tip_remove_subtask"),
                                    on_click=(None if _ro else _remove_row(sid, idx)),
                                    disabled=_ro, width=30, height=30)
                      if len(rows) > 1 else ft.Container(width=30))
        wts = getattr(app, "_tm_worktypes", None) or []
        if not row.get("type_id") and wts:
            row["type_id"] = wts[0]["id"]
        # Jira refuses a sub-task without these, so they are there from the start.
        for s in _ct_schema_for(row):
            if s.get("required") and _ct_renderable(s) and s["id"] not in _CT_SKIP_FIELDS | set(row.setdefault("shown", [])):
                row["shown"].append(s["id"])
        wt_dd = ft.Dropdown(
            options=[ft.DropdownOption(key=w["id"], text=w["name"]) for w in wts],
            value=(row.get("type_id") or None),
            hint_text=(strings.t("tm_loading_worktypes") if not wts else strings.t("tm_worktype")),
            text_size=12.5, dense=True, border_color=T.BORDER, focused_border_color=T.VIOLET,
            border_radius=T.R, width=220, disabled=(_ro or not wts), content_padding=pad)
        wt_dd.on_select = _set_ct_worktype(sid, idx)
        summ_tf = ft.TextField(
            value=row.get("summary", ""), on_change=_set_ct_summary(sid, idx),
            hint_text=strings.t("tm_subtask_summary"), text_size=12.5, dense=True, border_color=T.BORDER,
            focused_border_color=T.VIOLET, border_radius=T.R, disabled=_ro, content_padding=pad)
        top_row = ft.Row([lead, ft.Container(hover_field(summ_tf), expand=True), remove_btn],
                         spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)

        row_shown = row.get("shown", []) or []
        fields_col = ft.Column([_ct_field_block(sid, idx, _ct_spec(row, f))
                                for f in row_shown if _ct_spec(row, f)],
                               spacing=0, tight=True)
        _ct_fields_cols[(sid, idx)] = fields_col
        chips_row = ft.Row(_ct_chips(sid, idx), wrap=True, spacing=4, run_spacing=2, expand=True)
        _ct_chips_rows[(sid, idx)] = chips_row

        return ft.Container(ft.Column([
            top_row,
            ft.Container(height=8),
            ft.Row([ft.Text(strings.t("tm_worktype"), size=10.5, weight=ft.FontWeight.BOLD,
                            color=T.INK_3, width=70), wt_dd],
                   spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(height=8),
            ft.Container(fields_col, padding=ft.Padding.only(left=80)),
            ft.Row([ft.Text(strings.t("tm_add_field"), size=10.5, weight=ft.FontWeight.BOLD,
                            color=T.INK_3, width=70), chips_row],
                   spacing=10, vertical_alignment=ft.CrossAxisAlignment.START),
        ], spacing=0),
            padding=ft.Padding.only(top=(14 if idx else 2), bottom=14),
            border=(ft.Border.only(bottom=ft.BorderSide(1, T.BORDER_2))
                    if idx < len(rows) - 1 else None))

    def _build_ct_dynamic():
        stories_by_id = {s["id"]: s for s in app._tm_ct_stories}
        story_blocks = []
        for sid in app._tm_ct_selected:
            st = stories_by_id.get(sid, {})
            rows = app._tm_ct_rows.setdefault(sid, [])
            if not rows:
                rows.append(_tm_default_row(st))

            row_blocks = []
            for idx, row in enumerate(rows):
                if _can_edit_subtasks:
                    # Non-Azure: inline sub-task builder (work type + summary +
                    # fillable Details fields), no modal.
                    row_blocks.append(_build_subtask_create_row(sid, idx, row, rows))
                    continue
                tf = ft.TextField(
                    value=row.get("title", ""), on_change=_set_row_field(sid, idx, "title"),
                    text_size=12.5, dense=True, border_color=T.BORDER,
                    focused_border_color=T.VIOLET, border_radius=T.R, disabled=_ro,
                    content_padding=ft.Padding.symmetric(vertical=8, horizontal=10))
                # Only the FIRST row for a story shows the clickable story-id
                # link (it's the same story for every row in the batch); the
                # rest just show a small "#2", "#3"... index so the batch
                # still reads as a numbered list without repeating the link.
                lead_cell = (
                    R._id_link(app, sid, color=T.VIOLET_INK, weight=ft.FontWeight.BOLD,
                              width=70, font_family=T.F_MONO, size=12)
                    if idx == 0 else
                    ft.Text(f"#{idx + 1}", size=11.5, color=T.INK_3, width=70,
                           font_family=T.F_MONO, text_align=ft.TextAlign.CENTER))
                remove_btn = (
                    ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, icon_size=15,
                                 icon_color=T.INK_3, tooltip=strings.t("tm_tip_remove_task"),
                                 on_click=(None if _ro else _remove_row(sid, idx)),
                                 disabled=_ro, width=30, height=30)
                    if len(rows) > 1 else ft.Container(width=30))
                title_row = ft.Row([
                    lead_cell,
                    ft.Container(hover_field(tf), expand=True),
                    remove_btn,
                ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)

                due_field = _date_field(app, strings.t("tm_due_date"), row.get("due", ""),
                                        _set_row_field(sid, idx, "due"),
                                        on_after=_sync_ct_dynamic, disabled=_ro)
                est_tf = ft.TextField(
                    value=row.get("estimate", ""), on_change=_set_row_field(sid, idx, "estimate"),
                    text_size=12.5, dense=True, border_color=T.BORDER,
                    focused_border_color=T.VIOLET, border_radius=T.R, width=110, disabled=_ro,
                    hint_text=strings.t("tm_hint_hours"), keyboard_type=ft.KeyboardType.NUMBER,
                    content_padding=ft.Padding.symmetric(vertical=8, horizontal=10))
                comp_tf = ft.TextField(
                    value=row.get("completed", ""), on_change=_set_row_field(sid, idx, "completed"),
                    text_size=12.5, dense=True, border_color=T.BORDER,
                    focused_border_color=T.VIOLET, border_radius=T.R, width=110, disabled=_ro,
                    hint_text=strings.t("tm_hint_hours"), keyboard_type=ft.KeyboardType.NUMBER,
                    content_padding=ft.Padding.symmetric(vertical=8, horizontal=10))
                est_block = ft.Column([ft.Text(strings.t("tm_original_estimate"), size=10.5,
                                              weight=ft.FontWeight.BOLD, color=T.INK_3),
                                       hover_field(est_tf)], spacing=6, tight=True)
                comp_block = ft.Column([ft.Text(strings.t("tm_completed_work"), size=10.5,
                                                weight=ft.FontWeight.BOLD, color=T.INK_3),
                                        hover_field(comp_tf)], spacing=6, tight=True)
                import platform_caps as _pc_tm
                if _pc_tm.is_mobile():
                    # Desktop packs due_field(150) + a leading 80px alignment spacer
                    # + two 110-wide estimate boxes into one Row — 492px minimum
                    # before spacing, well past a ~390px phone, which is why Due
                    # date/Original estimate were getting clipped. Mobile drops the
                    # purely-cosmetic alignment spacer and wraps to two rows: Due
                    # date alone, then the two 110px estimate boxes together
                    # (220px + spacing comfortably fits).
                    fields_row = ft.Column([
                        due_field,
                        ft.Container(height=10),
                        ft.Row([est_block, comp_block], spacing=14,
                               vertical_alignment=ft.CrossAxisAlignment.END),
                    ], spacing=0)
                else:
                    fields_row = ft.Row([
                        ft.Container(width=80),
                        due_field, est_block, comp_block,
                    ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.END)

                # Due date / Original estimate / Completed work are Azure
                # time-tracking fields — the Jira create path never sends them
                # (create_child_tasks only uses title + parent). Hide them on
                # backends that edit sub-tasks via the rich "Edit sub-tasks"
                # dialog instead, so the row shows only the summary here.
                if _can_edit_subtasks:
                    fields_row = ft.Container(height=0)
                row_blocks.append(ft.Container(
                    ft.Column([title_row, ft.Container(height=(0 if _can_edit_subtasks else 10)),
                               fields_row], spacing=0),
                    padding=ft.Padding.only(top=(10 if idx else 0), bottom=10),
                    border=(ft.Border.only(bottom=ft.BorderSide(1, T.BORDER_2))
                           if idx < len(rows) - 1 else None)))

            at_max = len(rows) >= _TM_CT_MAX_ROWS
            add_btn = ft.TextButton(
                content=ft.Row([
                    ft.Icon(ft.Icons.ADD_CIRCLE_OUTLINE, size=16,
                           color=(T.INK_3 if (at_max or _ro) else T.VIOLET_INK)),
                    ft.Text((strings.t("tm_add_another_task") if not at_max
                            else strings.t("tm_max_tasks", n=_TM_CT_MAX_ROWS)),
                           size=12, weight=ft.FontWeight.W_600,
                           color=(T.INK_3 if (at_max or _ro) else T.VIOLET_INK)),
                ], spacing=6, tight=True),
                on_click=(None if (at_max or _ro) else _add_row(sid)), disabled=(at_max or _ro))

            story_blocks.append(ft.Container(
                ft.Column([
                    ft.Row([
                        ft.Text(f"#{sid} — {st.get('title', '') or '—'}", size=12.5,
                               weight=ft.FontWeight.BOLD, color=T.INK, expand=True,
                               max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(strings.t("tm_tasks_count", n=len(rows), max=_TM_CT_MAX_ROWS), size=11,
                               color=T.INK_3),
                    ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.Container(height=10),
                    ft.Column(row_blocks, spacing=0),
                    ft.Container(height=6),
                    add_btn,
                ], spacing=0),
                padding=14, margin=ft.Margin.only(bottom=10), bgcolor=T.CARD_2,
                border=ft.Border.all(1, T.BORDER_2), border_radius=T.R))

        # Non-Azure sub-task mode assigns via a per-field option, so it does NOT
        # require the global "Assign all to" — only a story selection.
        _can_create = (bool(app._tm_ct_selected)
                      and (bool(app._tm_ct_user) or _can_edit_subtasks)
                      and not app._tm_ct_busy and not _ro)
        btn = green_btn(
            (strings.t("tm_creating") if app._tm_ct_busy
             else (strings.t("tm_create_subtasks") if _can_edit_subtasks else strings.t("tm_create_child_tasks"))),
            icon=ft.Icons.ADD_TASK,
            on_click=((lambda e: _create_tasks(app)) if _can_create else None))
        try:
            btn.opacity = 1.0 if _can_create else 0.45
        except Exception:
            pass

        parts = []
        if story_blocks:
            parts += [ft.Container(height=14),
                     field_label(strings.t("tm_per_story_details")),
                     ft.Container(height=6),
                     ft.Column(story_blocks, spacing=0)]
        parts += [ft.Container(height=14), btn]
        return ft.Column(parts, spacing=0)

    def _set_row_field(sid, idx, field):
        def _h(v_or_e):
            rows = app._tm_ct_rows.get(sid) or []
            if idx >= len(rows):
                return
            # _date_field's on_pick calls back with a plain "YYYY-MM-DD"
            # string; TextField's on_change calls back with an event object
            # (e.control.value) — same handler covers both call shapes.
            val = v_or_e if isinstance(v_or_e, str) else v_or_e.control.value
            rows[idx][field] = val
        return _h

    def _add_row(sid):
        def _h(e):
            rows = app._tm_ct_rows.setdefault(sid, [])
            if len(rows) < _TM_CT_MAX_ROWS:
                st = {s["id"]: s for s in app._tm_ct_stories}.get(sid, {})
                rows.append(_tm_default_row(st))
            _sync_ct_dynamic()
        return _h

    def _remove_row(sid, idx):
        def _h(e):
            rows = app._tm_ct_rows.get(sid) or []
            if len(rows) > 1 and idx < len(rows):
                rows.pop(idx)
            _sync_ct_dynamic()
        return _h

    def _sync_ct_dynamic():
        if getattr(app, "_tm_screen_epoch", 0) != _my_epoch:
            # Same staleness check as _sync_report_dynamic — a full render
            # elsewhere has already replaced this cell.
            app.render()
            return
        cell = _ct_dynamic_cell[0]
        if cell is None:
            return
        try:
            cell.content = _build_ct_dynamic()
            cell.update()
        except Exception as _ex:
            # Was silent — a raise while building a per-story row (e.g. an
            # unsupported Flet control) left the section blank with no clue.
            try:
                import diag_log
                diag_log.log("task_manager._sync_ct_dynamic", _ex)
            except Exception:
                pass
            app.render()

    def _toggle_story(key, checked):
        s = set(app._tm_ct_selected)
        s.add(key) if checked else s.discard(key)
        app._tm_ct_selected = [x["id"] for x in app._tm_ct_stories if x["id"] in s]
        _sync_ct_dynamic()

    def _all_stories(checked):
        app._tm_ct_selected = [x["id"] for x in app._tm_ct_stories] if checked else []
        _sync_ct_dynamic()

    def _open_stories():
        app._tm_ct_open = not app._tm_ct_open

    def _set_ct_user(e):
        app._tm_ct_user = e.control.value or ""
        _sync_ct_dynamic()

    _ct_section_cell = [None]   # rebuilt-in-place: the WHOLE Section 2 card —
    # either the locked stack or the real interactive card — not just the
    # story-rows cell above. Needed as its own cell (distinct from
    # _ct_dynamic_cell) because the locked/unlocked decision itself has to
    # react to the scope toggle, which only ever does a PARTIAL update (see
    # _set_scope_mode above) — without this, flipping the toggle looked like
    # it did nothing to Section 2 until some unrelated full render caught up.

    def _build_ct_section():
        # Date range has no equivalent notion of "which stories" (that's a
        # sprint concept), so instead of quietly working off whatever sprint
        # happened to be picked last while in Sprint mode (the earlier
        # accepted trade-off), this whole section reads as fully LOCKED
        # whenever Date range is the active scope — same locked-card
        # treatment (skeleton rows + centered pill message) as Setup
        # screen's Step 3 "Task" card before Connect (main.py's
        # _task_locked), just with a message specific to this case. Read
        # fresh every call (not captured once) so this cell's own rebuild
        # always reflects whatever the toggle is set to AT THAT MOMENT.
        mode = getattr(app, "_tm_scope_mode", "sprint")
        # Lock Section 2 until stories can actually be loaded: Date range has
        # no sprint concept, AND Sprint mode with no sprint chosen yet has
        # nothing to load — both show the "Pick a sprint" locked card. Picking
        # a sprint (_set_iteration) full-renders and rebuilds this to unlock.
        locked = (mode == "dates") or not (getattr(app, "_tm_iteration", "") or "").strip()

        if locked:
            return [card(ft.Stack([
                ft.Column([
                    sec_head("2", strings.t("tm_create_subtasks" if _can_edit_subtasks else "tm_create_child_tasks"),
                             ft.Row([ft.Icon(ft.Icons.LOCK_OUTLINE, size=13, color=T.INK_3),
                                    ft.Text(strings.t("tm_locked"), size=11, color=T.INK_3,
                                           weight=ft.FontWeight.BOLD)], spacing=4, tight=True)),
                    ft.Container(height=14),
                    ft.Container(height=44, bgcolor=T.CARD_2,
                                border=ft.Border.all(1, T.BORDER), border_radius=T.R),
                    ft.Container(height=12),
                    ft.Container(height=44, bgcolor=T.CARD_2,
                                border=ft.Border.all(1, T.BORDER), border_radius=T.R),
                ], spacing=0),
                ft.Container(
                    ft.Container(
                        ft.Row([ft.Icon(ft.Icons.LOCK_OUTLINE, size=14, color=T.INK_2),
                               ft.Text(strings.t("tm_pick_sprint_load"), size=12,
                                      color=T.INK_2, weight=ft.FontWeight.BOLD)],
                              spacing=6, tight=True),
                        padding=ft.Padding.symmetric(vertical=14, horizontal=9),
                        bgcolor=T.CARD, border_radius=20, border=ft.Border.all(1, T.BORDER)),
                    alignment=ft.Alignment.CENTER, expand=True),
            ]), expand=True)]

        story_picker = (
            ft.Container(ft.Text(strings.t("tm_loading_stories"), color=T.INK_3, size=12), padding=10)
            if app._tm_ct_stories_loading else
            R._checkbox_multiselect(
                [(s["id"], f"#{s['id']} — {s['title']}") for s in app._tm_ct_stories],
                app._tm_ct_selected, _toggle_story, _all_stories,
                is_open=app._tm_ct_open, on_open=_open_stories,
                placeholder=strings.t("tm_select_stories"),
                empty=strings.t("tm_no_stories"),
                page=app.page, app=app, sync_key="tm_stories", disabled=_ro))

        # Confirmed via the live diagnostics log (page.on_error -> diag_log) that
        # the grey-box crash was NOT caused by having two searchable_dropdown
        # instances on this screen — that was an unconfirmed second opinion, ruled
        # out once the real Flutter error ("WrapParentData is not a subtype of
        # FlexParentData") pointed at kpi_strip's wrap=True instead (see the note
        # there). Safe to restore this as searchable now.
        ct_user_dd = searchable_dropdown(
            value=app._tm_ct_user or None, options=_member_opts(), disabled=_ro,
            hint_text=strings.t("tm_search_person"), text_size=13, border_color=T.BORDER,
            focused_border_color=T.VIOLET, border_radius=T.R,
            content_padding=ft.Padding.symmetric(vertical=8, horizontal=10),
            on_select=_set_ct_user)

        ct_dynamic = ft.Container(_build_ct_dynamic())
        _ct_dynamic_cell[0] = ct_dynamic

        section = [card(ft.Column([
            sec_head("2", strings.t("tm_create_subtasks" if _can_edit_subtasks else "tm_create_child_tasks")),
            ft.Container(height=10),
            ft.Column([field_label(strings.t("tm_user_stories"), req=True), story_picker], spacing=6),
            ft.Container(height=14),
            # "Assign all to" is an Azure-only bulk field — on Jira/Xray the
            # assignee is chosen per sub-task via the inline "＋ Add a field"
            # picker, so hide this to avoid a required-looking control the
            # sub-task create path never reads.
            (ft.Container(height=0) if _can_edit_subtasks else
             ft.Column([field_label(strings.t("tm_assign_all"), req=True), hover_field(ct_user_dd)],
                       spacing=6)),
            ct_dynamic,
        ], spacing=0))]

        banner2 = _status_banner(app._tm_ct_msg, app._tm_ct_busy)
        if banner2:
            section.append(banner2)

        ctres = app._tm_ct_result
        if ctres and ctres.get("errors"):
            section.append(ft.Container(
                ft.Column([ft.Text(e, size=12, color=T.RED) for e in ctres["errors"]], spacing=4),
                margin=ft.Margin.only(top=10), padding=12, bgcolor=T.RED_SOFT, border_radius=T.R))
        return section

    def _sync_ct_section():
        if getattr(app, "_tm_screen_epoch", 0) != _my_epoch:
            # Same staleness guard as _sync_report_dynamic/_sync_ct_dynamic —
            # a full render elsewhere has already replaced this cell.
            app.render()
            return
        cell = _ct_section_cell[0]
        if cell is None:
            return
        try:
            cell.content = ft.Column(_build_ct_section(), spacing=0)
            cell.update()
        except Exception:
            pass

    ct_section = ft.Container(ft.Column(_build_ct_section(), spacing=0))
    _ct_section_cell[0] = ct_section
    ct_body = [ct_section]
    # Expose the in-place section refresh so _create_tasks (module-level) can
    # update the button/banner/errors WITHOUT a full app.render() — a full
    # render resets scroll to the top (scroll_to is a no-op on Flet 0.85), which
    # is the "Create jumps me to the top" complaint.
    app._tm_sync_ct_section = _sync_ct_section

    body = ft.Column(
        report_body + [ft.Container(height=24)] + ct_body,
        spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)

    return app.shell(strings.t("tm_title"),
                     strings.t("tm_subtitle"),
                     body)
