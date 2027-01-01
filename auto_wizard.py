"""Automation as four guided steps: Stories, Website, Output, Check steps.

Every step's controls are built once and only shown or hidden, so moving
between steps never calls app.render(): typed values, the story picker and a
running Activity log are kept. The wizard's state is one dict on the app
(``state(app)``), so it also survives a full re-render.

Stories and Website move on by themselves a few seconds after they're filled
(with "Stay here"). Output takes one press, because with 'AI from story' it
starts the AI; Check steps then opens by itself. A step that was already passed
can be clicked to go back, and never moves on by itself again.
"""
import os
import time
from types import SimpleNamespace

import flet as ft

import automation_ai_source as ai_source
import backend_setup
import platform_caps
import step_review
import strings
import theme as T
from ui import card, ghost_btn, primary_btn

DELAY = 3.0          # seconds before a filled step moves on
TICK = 0.5


def state(app):
    st = app.__dict__.get("_auto_wiz")
    if not isinstance(st, dict):
        st = {"step": 1, "reached": 1, "entry": None, "armed": False, "armed_sig": None,
              "stay": False, "token": 0, "left": DELAY, "focused": set(), "snapshot": {},
              "writing": False, "show_log": False, "case": None, "editing": None,
              "excluded": set(), "added": set(), "accepted": None, "stories": {},
              "empty": set(), "open": set(), "invalid": set(), "run_accepted": None, "ui": {}}
        app._auto_wiz = st
    return st


def restart(app):
    """Back to the first step with nothing ticked, for a new sign-in. What was
    filled in stays; the "this is a test site" tick is asked for every time."""
    st = state(app)
    _cancel(st)
    st.update(step=1, reached=1, entry=None, stay=False, left=DELAY, focused=set(),
              snapshot={}, writing=False, show_log=False, case=None, editing=None,
              accepted=None, stories={}, empty=set(), invalid=set(), run_accepted=None)
    app._auto_live_confirm = False
    app._auto_inspection_confirm_invalid = False
    app._auto_invalid = set()


# ── what each step holds ───────────────────────────────────────────────────

def _text(app, attr):
    value = getattr(app, attr, "")
    return value.strip() if isinstance(value, str) else ""


def is_remote():
    return platform_caps.automation_is_remote()


def is_ai(app):
    return not is_remote() and bool(backend_setup.automation_uses_ai_source(app))


def selected_ids(app):
    return [str(s["id"]) for s in (getattr(app, "_auto_selected", None) or [])]


def _picked(app):
    """The chosen test cases: the story ids, or the file."""
    if backend_setup.automation_uses_file_source(app):
        if is_remote():
            return ((getattr(app, "_auto_upload", None) or {}).get("name") or "",)
        return (_text(app, "auto_test_case_file"),)
    return tuple(sorted(selected_ids(app)))


def signature(app, step):
    """What a step's answers are, to tell whether going back changed them."""
    if step == 1:
        mode = ("file" if backend_setup.automation_uses_file_source(app)
                else "ai" if is_ai(app) else "backend")
        return (mode,) + _picked(app)
    if step == 2:
        return (_text(app, "auto_site_url"), _text(app, "auto_login_url"),
                _text(app, "auto_login_user"), bool(getattr(app, "auto_live_inspection", True)))
    return (getattr(app, "_auto_target", "selenium"),
            tuple(app.creds.get("auto_browsers") or ["chrome"]),
            app.creds.get("auto_device") or "",
            _text(app, "auto_git_url" if is_remote() else "auto_local_path"))


def _arm_signature(app, step):
    """The part of a step whose change can start the countdown."""
    if step == 1:
        return _picked(app)
    return signature(app, step) + (bool(getattr(app, "auto_login_pass", "")),
                                   bool(getattr(app, "_auto_live_confirm", False)))


def complete(app, step):
    if step == 1:
        return bool(getattr(app, "_auto_buttons_ready", False))
    if step == 2:
        inspect = is_remote() or bool(getattr(app, "auto_live_inspection", True))
        if not _text(app, "auto_site_url"):
            return False
        if inspect and not getattr(app, "_auto_live_confirm", False):
            return False
        return not (inspect and _text(app, "auto_login_user") and not _text(app, "auto_login_pass"))
    if step == 3:
        return bool(_text(app, "auto_git_url" if is_remote() else "auto_local_path"))
    return False


def saved_cases(app):
    """{story id: cases} for the selected stories that have saved AI cases."""
    folder = _text(app, "auto_local_path")
    if not folder:
        return {}
    saved = ai_source.load_saved(os.path.normpath(folder))
    return {sid: saved[sid] for sid in selected_ids(app) if saved.get(sid)}


def missing_cases(app):
    """True while the AI still has to write cases for a selected story."""
    have = saved_cases(app)
    return not have or any(sid not in have and sid not in state(app)["empty"]
                           for sid in selected_ids(app))


def clickable(app, step):
    if step == 1:
        return True
    if not all(complete(app, n) for n in range(1, min(step, 4))):
        return False
    return step != 4 or not is_ai(app) or not missing_cases(app)


def changed(app):
    """The steps answered differently from when the run was last prepared."""
    snap = state(app)["snapshot"]
    return [n for n in (1, 2, 3) if n in snap and snap[n] != signature(app, n)]


def take_snapshot(app):
    state(app)["snapshot"] = {n: signature(app, n) for n in (1, 2, 3)}


def accepted(app):
    """The AI cases as shown on Check steps when Generate was pressed there."""
    return state(app)["run_accepted"]


def drop_excluded(app, cases_by_story):
    """Without the cases unticked on Check steps."""
    skip = state(app)["excluded"]
    return {sid: [c for c in cases if str(c.get("id")) not in skip]
            for sid, cases in cases_by_story.items()}


def name_of(app, step):
    if step == 1:
        return strings.t("wz_cases" if backend_setup.automation_uses_file_source(app) else "wz_stories")
    if step == 4:
        return strings.t("wz_check" if is_ai(app) else "wz_run" if is_remote() else "wz_generate")
    return strings.t("wz_site" if step == 2 else "wz_output")


# ── moving between steps ───────────────────────────────────────────────────

def _safe_update(*controls):
    for control in controls:
        try:
            control.update()
        except Exception:
            pass                       # not mounted (yet)


def _cancel(st):
    st["token"] += 1
    st["armed"], st["armed_sig"] = False, None


def go(app, step):
    st = state(app)
    step = max(1, min(4, step))
    if step > st["step"] and not clickable(app, step):
        return
    _cancel(st)
    st.update(step=step, stay=False, editing=None, show_log=False,
              entry=_arm_signature(app, step) if step < 3 else None)
    st["focused"].clear()
    st["reached"] = max(st["reached"], step)
    if step == 4:
        take_snapshot(app)
    refresh(app)
    scroller = getattr(app, "_left_scroll", None)
    if scroller is not None:
        async def _top():
            try:
                await scroller.scroll_to(offset=0)
            except Exception:
                pass
        try:
            app.page.run_task(_top)
        except Exception:
            pass


def _busy(app):
    """A field has the cursor, a picker is open or (phone) the log is being
    read: don't move on yet."""
    st = state(app)
    return bool(st["focused"] or (st["show_log"] and st["ui"].get("log") is not None)
                or getattr(app, "_auto_plan_open", False)
                or getattr(app, "_auto_story_open", False))


def poke(app):
    """Something on the current step changed: start or stop the countdown."""
    st = state(app)
    if not st["ui"] or st["writing"]:
        return
    step = st["step"]
    if step in (1, 2):
        sig = _arm_signature(app, step)
        if (complete(app, step) and sig != st["entry"] and step >= st["reached"]
                and not st["stay"] and not getattr(app, "_auto_running", False)
                and not changed(app)):
            if not st["armed"] or st["armed_sig"] != sig:
                st["token"] += 1
                st.update(armed=True, armed_sig=sig, left=DELAY)
                app._bg(lambda token=st["token"]: _countdown(app, token))
        else:
            _cancel(st)
    refresh(app)


def _countdown(app, token):
    st = state(app)
    was_busy = _busy(app)
    while st["left"] > 0:
        time.sleep(TICK)
        if st["token"] != token or not st["armed"]:
            return
        if getattr(app, "active", None) != "automation":
            _cancel(st)
            return
        busy = _busy(app)
        st["left"] = DELAY if busy else st["left"] - TICK
        if busy != was_busy:           # the bar comes or goes
            was_busy = busy
            app.ui_safe(lambda: _paint_footer(app))
        elif not busy and st["left"] > 0:
            app.ui_safe(lambda: _tick(app))

    def _move():
        if st["token"] == token and st["armed"]:
            go(app, st["step"] + 1)
    app.ui_safe(_move)


def _countdown_values(app):
    st = state(app)
    left = max(0.0, st["left"])
    text = strings.t("wz_opening", name=name_of(app, st["step"] + 1), s=max(1, int(left + 0.9)))
    return text, 1 - left / DELAY


def _tick(app):
    ui = state(app)["ui"]
    if ui.get("cd_text") is None:
        return
    ui["cd_text"].value, ui["cd_bar"].value = _countdown_values(app)
    _safe_update(ui["cd_text"], ui["cd_bar"])


def watch_fields(app, root):
    """Hold the countdown while a text field has the cursor."""
    st = state(app)

    def walk(control, depth=0):
        if control is None or depth > 9:
            return
        if type(control).__name__ == "TextField":
            key, old_focus = id(control), control.on_focus
            old_blur, old_change = control.on_blur, control.on_change

            def focus(e, k=key, prev=old_focus):
                if prev:
                    prev(e)
                st["focused"].add(k)

            def blur(e, k=key, prev=old_blur):
                if prev:
                    prev(e)
                # No repaint here: a click on a tab or button leaves the field
                # first, and lost its target when that was replaced. What the
                # field holds was shown on change; the countdown sees the rest.
                st["focused"].discard(k)

            def change(e, prev=old_change):
                if prev:
                    prev(e)
                poke(app)

            control.on_focus, control.on_blur, control.on_change = focus, blur, change
            return
        children = getattr(control, "controls", None)
        if isinstance(children, list):
            for child in children:
                walk(child, depth + 1)
        walk(getattr(control, "content", None), depth + 1)

    walk(root)


# ── small pieces ───────────────────────────────────────────────────────────

def _page_width(app):
    try:
        return float(app.page.width or 1120)
    except Exception:
        return 1120.0


def _stepper(app):
    st = state(app)
    stacked = is_remote() or _page_width(app) < 1340
    stale = bool(changed(app)) and st["step"] < 4
    tabs = []
    for n in (1, 2, 3, 4):
        active = n == st["step"]
        redo = stale and n == 4
        done = not active and not redo and n < 4 and n <= st["reached"] and complete(app, n)
        can = not active and (n < st["step"] or clickable(app, n))
        dot = ft.Container(
            ft.Icon(ft.Icons.CHECK, size=13, color="#FFFFFF") if done
            else ft.Icon(ft.Icons.REFRESH, size=13, color=T.VIOLET_INK) if redo
            else ft.Text(str(n), size=11, weight=ft.FontWeight.W_800,
                         color="#FFFFFF" if active else T.INK_3),
            width=22, height=22, border_radius=11, alignment=ft.Alignment.CENTER,
            bgcolor=T.GREEN if done else T.VIOLET if active else T.CARD_2)
        label = ft.Text(name_of(app, n), size=11 if stacked else 12, weight=ft.FontWeight.BOLD,
                        color=T.INK if (active or done or redo) else T.INK_3, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS, text_align=ft.TextAlign.CENTER)
        inner = (ft.Column([dot, label], spacing=3, tight=True,
                           horizontal_alignment=ft.CrossAxisAlignment.CENTER) if stacked
                 else ft.Row([dot, label], spacing=8, tight=True))
        tabs.append(ft.Container(
            inner, expand=True, alignment=ft.Alignment.CENTER,
            padding=ft.Padding.symmetric(horizontal=4, vertical=7), border_radius=T.R,
            bgcolor=T.VIOLET_SOFT if active else T.CARD,
            border=ft.Border.all(2 if active else 1, T.VIOLET if (active or redo) else T.BORDER),
            on_click=(lambda e, k=n: go(app, k)) if can else None))
    return ft.Row(tabs, spacing=6)


def _after_change(control, then):
    """Calls then() after every change of a text field in control."""
    if isinstance(control, ft.TextField):
        before = control.on_change

        def change(e):
            if before:
                before(e)
            then()
        control.on_change = change
        return
    for child in [*(getattr(control, "controls", None) or []), getattr(control, "content", None)]:
        if isinstance(child, ft.Control):
            _after_change(child, then)


def fold(app, key, title, icon, value, body):
    """A closed section that opens in place. ``value`` says whether it's set; as
    a function it is asked again whenever a field in ``body`` changes."""
    st = state(app)
    title, asked = strings.t(title), value if callable(value) else lambda: value
    said = ft.Text(size=11, color=T.INK_3, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)

    def say():
        said.value = strings.t("wz_on" if asked() else "wz_off")
    say()
    if callable(value):
        _after_change(body, lambda: (say(), _safe_update(said)))
    arrow = ft.Icon(ft.Icons.KEYBOARD_ARROW_UP if key in st["open"] else ft.Icons.KEYBOARD_ARROW_DOWN,
                    size=18, color=T.VIOLET_INK)
    holder = ft.Container(body, visible=key in st["open"], padding=ft.Padding.only(top=8))

    def toggle(e):
        st["open"].symmetric_difference_update({key})
        holder.visible = key in st["open"]
        arrow.name = ft.Icons.KEYBOARD_ARROW_UP if holder.visible else ft.Icons.KEYBOARD_ARROW_DOWN
        _safe_update(holder, arrow)

    head = ft.Container(
        ft.Row([ft.Icon(icon, size=16, color=T.VIOLET_INK),
                ft.Text(title, size=12.5, weight=ft.FontWeight.BOLD, color=T.INK),
                said, arrow], spacing=8),
        padding=ft.Padding.symmetric(horizontal=12, vertical=10), bgcolor=T.CARD_2,
        border=ft.Border.all(1, T.BORDER), border_radius=T.R, on_click=toggle)
    return ft.Column([head, holder], spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


# ── footer ─────────────────────────────────────────────────────────────────

def _redo_bar(app, step):
    kept = 1 not in changed(app) and is_ai(app)
    notes = [(True, "wz_kept")] if kept else []
    keys = {1: "wz_redo_stories" if is_ai(app) else "wz_redo_selection",
            2: "wz_redo_site", 3: "wz_redo_output"}
    notes += [(False, keys[n]) for n in changed(app)]
    rows = [ft.Text(strings.t("wz_changed"), size=12, weight=ft.FontWeight.W_800, color=T.INK)]
    for keep, key in notes:
        rows.append(ft.Row(
            [ft.Icon(ft.Icons.CHECK_CIRCLE_OUTLINE if keep else ft.Icons.REFRESH, size=14,
                     color=T.GREEN if keep else T.VIOLET_INK),
             ft.Text(strings.t(key), size=11, color=T.INK, expand=True)], spacing=6))
    state_ = state(app)
    target = next((n for n in range(state_["reached"], step, -1) if clickable(app, n)), step + 1)
    if step == 3 and is_ai(app) and missing_cases(app):
        button = primary_btn(strings.t("wz_write"), icon=ft.Icons.AUTO_AWESOME, expand=True,
                             disabled=not complete(app, 3), on_click=lambda e: write_cases(app))
    else:
        button = primary_btn(strings.t("wz_continue", name=name_of(app, target)),
                             icon=ft.Icons.ARROW_FORWARD, expand=True,
                             disabled=not complete(app, step), on_click=lambda e: go(app, target))
    rows.append(button)
    return ft.Container(ft.Column(rows, spacing=4, tight=True), bgcolor=T.VIOLET_SOFT,
                        border=ft.Border.all(1, T.VIOLET), border_radius=T.R, padding=10)


def _footer(app):
    st = state(app)
    step = st["step"]
    if st["writing"]:
        return ft.Row([ft.ProgressRing(width=16, height=16, stroke_width=2, color=T.VIOLET),
                       ft.Text(strings.t(st["writing"] if isinstance(st["writing"], str) else "wz_writing"), size=12, color=T.INK,
                               weight=ft.FontWeight.BOLD, expand=True),
                       ghost_btn(strings.t("auto_stop"), icon=ft.Icons.STOP_CIRCLE,
                                 on_click=lambda e: app._stop_automation())], spacing=10)
    if getattr(app, "_auto_running", False) or step == 4:
        return None                    # the Generate / Stop / Push buttons show
    if changed(app):
        return _redo_bar(app, step)
    if step in (1, 2) and st["armed"] and not _busy(app):
        def stay(e):
            _cancel(st)
            st["stay"] = True
            refresh(app)
        text, done = _countdown_values(app)
        ui = st["ui"]
        ui["cd_text"] = ft.Text(text, size=12, weight=ft.FontWeight.BOLD, color=T.INK)
        ui["cd_bar"] = ft.ProgressBar(value=done, color=T.VIOLET, bgcolor=T.TRACK, height=4)
        return ft.Container(
            ft.Row([ft.Column([ui["cd_text"], ui["cd_bar"]], spacing=5, expand=True),
                ghost_btn(strings.t("wz_stay"), on_click=stay)], spacing=10),
            bgcolor=T.VIOLET_SOFT, border=ft.Border.all(1, T.VIOLET), border_radius=T.R,
            padding=ft.Padding.symmetric(horizontal=10, vertical=6))
    write = step == 3 and is_ai(app) and missing_cases(app)
    button = primary_btn(
        strings.t("wz_write") if write else strings.t("wz_next", name=name_of(app, step + 1)),
        icon=ft.Icons.AUTO_AWESOME if write else ft.Icons.ARROW_FORWARD, expand=True,
        disabled=not complete(app, step),
        on_click=(lambda e: write_cases(app)) if write else (lambda e: go(app, step + 1)))
    controls = [button]
    if write:
        controls.append(ft.Text(strings.t("wz_write_note"), size=10.5, color=T.INK_3,
                                text_align=ft.TextAlign.CENTER))
    return ft.Column(controls, spacing=4, tight=True,
                     horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


def _paint_footer(app):
    ui = state(app)["ui"]
    if not ui:
        return
    body = _footer(app)
    ui["footer"].content, ui["footer"].visible = body, body is not None
    _safe_update(ui["footer"])


# ── step 4 ─────────────────────────────────────────────────────────────────

def _summary(app):
    if backend_setup.automation_uses_file_source(app):
        source = os.path.basename(_picked(app)[0])
    else:
        source = ", ".join(selected_ids(app)[:8]) + ("…" if len(selected_ids(app)) > 8 else "")
    target = str(getattr(app, "_auto_target", "selenium")).title()
    browsers = ", ".join(b.title() for b in (app.creds.get("auto_browsers") or ["chrome"]))
    rows = [("wz_sum_source", source), ("wz_sum_site", _text(app, "auto_site_url")),
            ("wz_sum_output", "%s · %s" % (target, browsers)),
            (("wz_sum_repo", _text(app, "auto_git_url")) if is_remote()
             else ("wz_sum_folder", _text(app, "auto_local_path")))]
    return card(ft.Column(
        [ft.Text(strings.t("wz_summary"), size=14, weight=ft.FontWeight.W_800, color=T.INK)]
        + [ft.Column([ft.Text(strings.t(key), size=10.5, color=T.INK_3, weight=ft.FontWeight.BOLD),
                      ft.Text(value or "—", size=12.5, color=T.INK)], spacing=1, tight=True)
           for key, value in rows], spacing=8, tight=True))


def _stories(app, ids):
    """Story objects for the review: the fetched ones, else title only."""
    st = state(app)
    titles = {str(s["id"]): s.get("title", "") for s in (getattr(app, "_auto_selected", None) or [])}
    return [st["stories"].get(sid) or SimpleNamespace(
        id=sid, fields={"System.Title": titles.get(sid, ""),
                        # Unknown until fetched, so not flagged as missing.
                        "Microsoft.VSTS.Common.AcceptanceCriteria": "-"}) for sid in ids]


def _toast_locked(app):
    app._toast(strings.t("sr_log_locked"))


def _save_steps(app, case_id, steps):
    try:
        ok = step_review.replace_case_steps(os.path.normpath(_text(app, "auto_local_path")),
                                            case_id, steps)
    except OSError:
        _toast_locked(app)
        return False
    if not ok:
        app._toast(strings.t("wz_keep_one"))
    return ok


def _icon_button(icon, tip, on_click, disabled=False):
    return ft.IconButton(icon=icon, icon_size=16, tooltip=tip, on_click=on_click, disabled=disabled,
                         icon_color=T.INK_3 if disabled else T.VIOLET_INK,
                         padding=0, width=28, height=28)


def _check_view(app):
    if not is_ai(app):
        return _summary(app)
    import engine as E
    import step_review_ui
    st = state(app)
    by_story = saved_cases(app)
    cases = [c for sid in selected_ids(app) for c in by_story.get(sid, [])]
    if not cases:
        return card(ft.Text(strings.t("wz_no_cases"), size=12.5, color=T.INK_2))
    report = step_review.review(E, _stories(app, list(by_story)), by_story)
    flagged = {item["case_id"]: item for item in report["items"]}
    st["accepted"] = step_review.fingerprint(by_story)
    ids = [str(c.get("id")) for c in cases]
    current = st["case"] if st["case"] in ids else next((i for i in ids if i in flagged), ids[0])
    st["case"] = current
    case = cases[ids.index(current)]

    def repaint():
        _paint_check(app)

    def pick(case_id):
        st.update(case=case_id, editing=None)
        repaint()

    def include(case_id, on):
        (st["excluded"].discard if on else st["excluded"].add)(case_id)

    rows = [ft.Text(strings.t("wz_counts", ready=report["ready"], bad=report["total"] - report["ready"]),
                    size=11, color=T.INK_3, weight=ft.FontWeight.BOLD)]
    for one in cases:
        cid = str(one.get("id"))
        item = flagged.get(cid)
        note = (strings.t("wz_case_bad", n=len(item["issues"]) + int(item["no_criteria"]))
                if item else strings.t("wz_case_ready"))
        rows.append(ft.Container(
            ft.Row([
                ft.Checkbox(value=cid not in st["excluded"], active_color=T.VIOLET,
                            tooltip=strings.t("wz_include"),
                            on_change=lambda e, c=cid: include(c, bool(e.control.value))),
                ft.Column([ft.Text(one.get("title", ""), size=11.5, color=T.INK, max_lines=2,
                                   weight=ft.FontWeight.BOLD if cid == current else ft.FontWeight.W_500,
                                   overflow=ft.TextOverflow.ELLIPSIS),
                           ft.Text(note, size=10, weight=ft.FontWeight.BOLD,
                                   color=T.VIOLET_INK if item else T.GREEN)],
                          spacing=1, expand=True, tight=True)], spacing=4),
            padding=ft.Padding.symmetric(horizontal=6, vertical=4), border_radius=T.R_SM,
            bgcolor=T.VIOLET_SOFT if cid == current else T.CARD_2,
            border=ft.Border.all(2 if cid == current else 1, T.VIOLET if cid == current else T.BORDER),
            on_click=lambda e, c=cid: pick(c)))
    listing = card(ft.Column(rows, spacing=6, tight=True,
                             horizontal_alignment=ft.CrossAxisAlignment.STRETCH))

    steps = [dict(s) for s in case.get("steps") or []]

    def shift(index, by):
        copy = [dict(s) for s in steps]
        step_review.move(copy, index, by)
        if _save_steps(app, current, copy):
            repaint()

    def remove(index):
        if _save_steps(app, current, [s for i, s in enumerate(steps) if i != index]):
            repaint()

    def edit(index):
        st["editing"] = index
        repaint()

    def editor(index):
        old = steps[index] if index < len(steps) else {"action": "", "expected": ""}

        def box(value, hint):
            return ft.TextField(value=value, hint_text=strings.t(hint), text_size=12, dense=True,
                                multiline=True, min_lines=1, max_lines=4, border_color=T.BORDER,
                                focused_border_color=T.VIOLET, border_radius=T.R_SM)
        action, expected = box(old.get("action", ""), "sr_action"), box(old.get("expected", ""), "sr_expected")

        def save(e):
            new = {"action": (action.value or "").strip(), "expected": (expected.value or "").strip()}
            copy = [dict(s) for s in steps]
            if index < len(copy):
                copy[index] = new
            else:
                copy.append(new)
                st["added"].add((current, step_review.split_action(new["action"])[1]))
            if _save_steps(app, current, copy):
                st["editing"] = None
                repaint()

        def cancel(e):
            st["editing"] = None
            repaint()

        return ft.Container(
            ft.Column([action, expected,
                       ft.Row([ghost_btn(strings.t("main_cancel"), on_click=cancel),
                               primary_btn(strings.t("sr_save"), on_click=save)],
                              spacing=8, alignment=ft.MainAxisAlignment.END)], spacing=6, tight=True),
            padding=8, border_radius=T.R_SM, bgcolor=T.VIOLET_SOFT, border=ft.Border.all(2, T.VIOLET))

    title = [ft.Text(case.get("title", ""), size=13.5, weight=ft.FontWeight.W_800, color=T.INK)]
    if current in flagged:
        title.append(ft.Text(step_review_ui.issue_text(flagged[current]), size=11, color=T.VIOLET_INK))
    for n, step in enumerate(steps):
        if st["editing"] == n:
            title.append(editor(n))
            continue
        pre, action = step_review.split_action(step.get("action"))
        new = (current, action) in st["added"]
        head = [ft.Text(action, size=12, color=T.INK, weight=ft.FontWeight.BOLD, expand=True)]
        if new:
            head.append(ft.Container(
                ft.Text(strings.t("wz_new"), size=10, color="#FFFFFF", weight=ft.FontWeight.BOLD),
                bgcolor=T.VIOLET, border_radius=20, padding=ft.Padding.symmetric(horizontal=8, vertical=1)))
        body = [ft.Row(head, spacing=8, vertical_alignment=ft.CrossAxisAlignment.START)]
        if pre:
            body.append(ft.Text(strings.t("wz_precondition", text=pre), size=10.5, color=T.INK_3))
        if step.get("expected"):
            body.append(ft.Text(step["expected"], size=10.5, color=T.INK_2))
        buttons = ft.Row([
            _icon_button(ft.Icons.EDIT_OUTLINED, strings.t("wz_edit"), lambda e, i=n: edit(i)),
            _icon_button(ft.Icons.ARROW_UPWARD, strings.t("sr_up"), lambda e, i=n: shift(i, -1), n == 0),
            _icon_button(ft.Icons.ARROW_DOWNWARD, strings.t("sr_down"), lambda e, i=n: shift(i, 1),
                         n == len(steps) - 1),
            _icon_button(ft.Icons.DELETE_OUTLINE, strings.t("sr_delete"), lambda e, i=n: remove(i)),
        ], spacing=0, tight=True)
        title.append(ft.Container(
            ft.Row([ft.Text("%d" % (n + 1), size=11, color=T.INK_3, weight=ft.FontWeight.BOLD),
                    ft.Column(body, spacing=2, tight=True, expand=True), buttons], spacing=8),
            padding=ft.Padding.only(left=10, right=4, top=6, bottom=6), border_radius=T.R_SM,
            bgcolor=T.VIOLET_SOFT if new else T.CARD_2,
            border=ft.Border.all(2 if new else 1, T.VIOLET if new else T.BORDER)))
    if st["editing"] == len(steps):
        title.append(editor(len(steps)))
    title.append(ghost_btn(strings.t("sr_add_step"), icon=ft.Icons.ADD, expand=True,
                           on_click=lambda e: edit(len(steps))))
    editing = card(ft.Column(title, spacing=8, tight=True,
                             horizontal_alignment=ft.CrossAxisAlignment.STRETCH))
    if _page_width(app) >= 1340:       # room for two columns beside the log
        return ft.Row([ft.Container(listing, width=240), ft.Container(editing, expand=True)],
                      spacing=12, vertical_alignment=ft.CrossAxisAlignment.START)
    return ft.Column([listing, editing], spacing=12, tight=True,
                     horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


def _paint_check(app):
    ui = state(app)["ui"]
    if ui:
        ui["check"].content = _check_view(app)
        _safe_update(ui["check"])


# ── the screen ─────────────────────────────────────────────────────────────

def refresh(app):
    """Show the current step. In place; safe before the controls are mounted."""
    st = state(app)
    ui = st["ui"]
    if not ui:
        return
    step = st["step"]
    running = bool(getattr(app, "_auto_running", False))
    ui["stepper"].content = _stepper(app)
    moved = []
    for n, panel in ui["panels"].items():
        if getattr(panel, "visible", None) is not (n == step):
            panel.visible = n == step
            moved.append(panel)
    if step == 4:
        ui["check"].content = _check_view(app)
        ui["check"].disabled = running          # the run already has the cases
    body = _footer(app)
    ui["footer"].content, ui["footer"].visible = body, body is not None
    ui["actions"].visible = not st["writing"] and (running or step == 4)
    if ui.get("log") is not None:      # phone: the log takes the step's place
        ui["log"].visible = st["show_log"]
        ui["scroll"].visible = not st["show_log"]
        ui["toggle"].content = _log_toggle(app)
        _safe_update(ui["log"], ui["scroll"], ui["toggle"])
    _safe_update(ui["stepper"], *moved, ui["check"], ui["footer"], ui["actions"])


def _log_toggle(app):
    st = state(app)

    def flip(e):
        st["show_log"] = not st["show_log"]
        refresh(app)
    return ghost_btn(strings.t("wz_hide_log" if st["show_log"] else "wz_show_log"),
                     icon=ft.Icons.TERMINAL, expand=True, on_click=flip)


def _invalid_step(app):
    """The first step holding a field the last Generate press rejected."""
    fields = {"auto_test_case_file": 1, "auto_site_url": 2, "auto_login_pass": 2,
              "auto_local_path": 3, "auto_git_url": 3}
    bad = {a for a in (getattr(app, "_auto_invalid", None) or set()) if a in fields}
    if getattr(app, "_auto_inspection_confirm_invalid", False) is True:
        bad.add("confirm")
    st = state(app)
    if bad == st["invalid"]:
        return None
    st["invalid"] = bad
    return min((fields.get(a, 2) for a in bad), default=None)


def build(app, panels, actions, tips, log=None):
    """The form side of the screen: the steps, the current step's cards and,
    pinned under them, what to press next. ``panels`` is {step: [controls]}.
    On a phone ``log`` (the Activity card) opens in the step's place."""
    st = state(app)
    running = bool(getattr(app, "_auto_running", False))
    bad = _invalid_step(app)
    if bad:
        st["step"] = bad
    while st["step"] > 1 and not running and not st["writing"] and not clickable(app, st["step"]) \
            and not bad:
        st["step"] -= 1
    st["reached"] = max(st["reached"], st["step"])
    if running and not st["writing"]:
        take_snapshot(app)
    if st["entry"] is None and st["step"] < 3:
        st["entry"] = _arm_signature(app, st["step"])
    st["focused"].clear()

    stretch = ft.CrossAxisAlignment.STRETCH
    ui = {"stepper": ft.Container(), "check": ft.Container(), "footer": ft.Container(),
          "actions": actions}
    ui["panels"] = {n: ft.Column(list(panels[n]), spacing=14, horizontal_alignment=stretch)
                    for n in (1, 2, 3)}
    ui["panels"][4] = ft.Column([ui["check"]], horizontal_alignment=stretch)
    left = ft.Column([
        *ui["panels"].values(),
        tips,
    ], spacing=14, scroll=ft.ScrollMode.AUTO, expand=True, horizontal_alignment=stretch)
    ui["scroll"] = left
    column = [ui["stepper"], left]
    if log is not None:
        ui["log"] = ft.Container(log, expand=True, visible=False)
        ui["toggle"] = ft.Container()
        column.append(ui["log"])
    column += [ui["footer"], actions]
    if log is not None:
        column.append(ui["toggle"])
    st["ui"] = ui
    for control in ui["panels"][2].controls + ui["panels"][3].controls:
        watch_fields(app, control)
    refresh(app)
    poke(app)
    return ft.Column(column, spacing=10, expand=True, horizontal_alignment=stretch)


def on_run(app, starting):
    """A run started or finished (refresh_run_ui)."""
    st = state(app)
    if starting:
        _cancel(st)
        if not st["writing"]:
            st["run_accepted"] = st["accepted"] if st["step"] == 4 else None
            take_snapshot(app)
    refresh(app)


# ── 'AI from story': write the cases, then open Check steps ────────────────

def write_cases(app):
    """Ask the AI for the selected stories' cases only (nothing is inspected or
    generated yet), then show them on Check steps."""
    import engine as E
    import automation
    import claude_run
    if getattr(app, "_auto_running", False):
        app._toast(strings.t("main_auto_running"))
        return
    if (getattr(app, "_reg_busy", False) or getattr(app, "_cp_busy", False)
            or getattr(app, "_cp_stories_loading", False)):
        app._toast(strings.t("main_plan_generating"))
        return
    if not (complete(app, 1) and _text(app, "auto_local_path")):
        return
    if not app.connected and not app._apply_saved_ai_creds():
        app._toast(strings.t("main_api_key_required_provider"))
        return
    st = state(app)
    _cancel(st)
    app._save_git_creds()
    app._auto_running = True
    app._auto_stop = False
    app._auto_paused = False
    try:
        E.clear_stop()
    except Exception:
        pass
    app._auto_log = []
    app._reset_auto_retry_state()
    app._auto_log_toggles = {}
    app._auto_result = None
    st.update(writing=True, show_log=True, empty=set(), case=None, editing=None,
              excluded=set(), run_accepted=None)
    if not automation.refresh_run_ui(app, starting=True):
        app.render()
    ids = selected_ids(app)
    raw_ids = [s["id"] for s in app._auto_selected]
    folder = os.path.normpath(_text(app, "auto_local_path"))

    def cb(msg, tone="dim"):
        app._auto_logmsg(msg, tone)

    if claude_run.on(app):
        cb(strings.t("cg_begin"), "info")

    def work():
        ok = False
        try:
            ops = backend_setup.generation_ops(app)
            if ops is None:
                cb("Connecting to Azure DevOps...", "dim")
                E.connect_azure_sdk(app.project)
                stories = E.fetch_stories(raw_ids)
            else:
                stories = ops.fetch_stories(raw_ids)
            cases = ai_source.cases_for_stories(E, folder, stories, log=cb,
                                                should_stop=lambda: app._auto_stop)
            st["stories"].update({str(s.id): s for s in stories})
            st["empty"] = {sid for sid in ids if not cases.get(sid)}
            ok = not app._auto_stop and any(cases.values())
            if ok:
                cb(strings.t("wz_written"), "ok")
        except E.StopRequested:
            pass
        except Exception as ex:      # noqa: BLE001 - shown in the log
            app._auto_result = ("failed", str(ex)[:120])
            cb("Automation failed: %s" % str(ex)[:200], "err")
        finally:
            if app._auto_stop:
                app._auto_result = ("stopped", "")
                cb("Stopped.", "warn")
            app._auto_running = False
            app._auto_stop = False

            def done():
                st["writing"] = False
                if not automation.refresh_run_ui(app):
                    app.render()
                if ok and getattr(app, "active", None) == "automation":
                    go(app, 4)
                elif ok:
                    st["step"] = st["reached"] = 4
                    take_snapshot(app)
            app.ui_safe(done)

    app._bg(claude_run.around(app, work))
