"""The review dialog for the failed tests of the last run: each one with its
verdict, a place to correct it, and a bug draft to copy or file."""
import os
import re

import flet as ft

import backend_setup
import bug_report
import engine as E
import failed_tests
import platform_caps
import run_results
import strings
import theme as T
from ui import green_btn, primary_btn
from ui import ghost_btn as _ghost_btn

MAX_SHOT = 10 * 1024 * 1024
_IMAGES = (".png", ".jpg", ".jpeg", ".webp")
_TONES = {"app_bug": ("RED", "RED_SOFT"), "test_problem": ("AMBER", "AMBER_SOFT"),
          "environment": ("VIOLET_INK", "VIOLET_SOFT"), "unknown": ("INK_2", "CARD_2")}


def ghost_btn(*args, **kw):
    """Looking and copying stay open to a read-only viewer; filing does not."""
    return _ghost_btn(*args, ignore_ro=True, **kw)


def _place(app):
    """(project folder, framework) of the project the Automation screen works on."""
    folder = getattr(app, "_auto_out_dir", None) or app._auto_project_dir()
    if not folder:
        return "", ""
    target = getattr(app, "_auto_target", "") or ""
    path = run_results.RESULT_FILES.get(target)
    if not path or not os.path.isfile(os.path.join(folder, *path.split("/"))):
        target = failed_tests.target_of(folder) or ""
    return folder, target


def button_content(app):
    """The "Review N failed tests" button, or None when nothing failed."""
    if platform_caps.is_mobile() or getattr(app, "_auto_running", False):
        return None
    folder, target = _place(app)
    n = failed_tests.count(folder, target) if target else 0
    if not n:
        return None
    return ghost_btn(strings.t("ft_review_n", n=n), icon=ft.Icons.BUG_REPORT_OUTLINED, expand=True,
                     on_click=lambda e: open_review(app))


def screenshot_path(folder, item):
    """The full path of a failure's picture. Only pictures: this path is opened
    with the system's default app, and the project folder is not ours alone."""
    rel = item.get("screenshot") or ""
    if os.path.splitext(rel)[1].lower() not in _IMAGES:
        return ""
    path = os.path.join(folder, *rel.split("/"))
    return path if os.path.isfile(path) else ""


def _screenshot_file(folder, item):
    path = screenshot_path(folder, item)
    try:
        if path and os.path.getsize(path) <= MAX_SHOT:
            with open(path, "rb") as f:
                return "failure" + os.path.splitext(path)[1].lower(), f.read()
    except OSError:
        pass
    return None


def _refresh(*controls):
    for c in controls:
        try:
            c.update()
        except Exception:
            pass        # not on the page yet, or the dialog was closed meanwhile


def _text(value, size=12.5, color=None, bold=False, **kw):
    rtl = kw.pop("rtl", None)
    if rtl is None and E._starts_rtl(value):          # an Arabic title in an English window
        rtl = True
    elif rtl is None and strings.ui_is_rtl() and re.search("[A-Za-z]", value or "") and not re.search("[\u0590-\u08ff]", value):
        rtl = False                                   # and an English one in an Arabic window
    if rtl is not None:
        kw = dict({"rtl": rtl, "text_align": ft.TextAlign.RIGHT if rtl else ft.TextAlign.LEFT}, **kw)
    if rtl:
        value = re.sub('"[^"]*"', "\u2068\\g<0>\u2069", value)       # keeps the "?" of a quoted English text at its end
    elif rtl is False and strings.ui_is_rtl():        # Flet doesn't send rtl=False, so the lines say it themselves
        value = "\n".join("\u2066%s\u2069" % line for line in value.split("\n"))
    return ft.Text(value, size=size, color=color or T.INK_2,
                   weight=ft.FontWeight.W_700 if bold else ft.FontWeight.W_500, **kw)


def _chip(verdict):
    ink, soft = _TONES.get(verdict, _TONES["unknown"])
    return ft.Container(_text(strings.t("ft_" + verdict), 11.5, getattr(T, ink), True), bgcolor=getattr(T, soft),
                        border_radius=999, padding=ft.Padding.symmetric(horizontal=10, vertical=3))


def _box(content, bg=None, line=None):
    return ft.Container(content, bgcolor=bg or T.CARD_2, border=ft.Border.all(1, line or T.BORDER),
                        border_radius=T.R, padding=12)


def _dropdown(value, options, on_select, width):
    return ft.Dropdown(value=value, options=[ft.DropdownOption(key=k, text=v) for k, v in options], width=width,
                       text_size=12.5, dense=True, filled=True, fill_color=T.CARD_2, border_color=T.BORDER, focused_border_color=T.VIOLET,
                       border_radius=T.R, content_padding=ft.Padding.symmetric(vertical=6, horizontal=10),
                       on_select=on_select)


def open_review(app):
    folder, target = _place(app)

    def work():
        try:
            typed = (getattr(app, "auto_login_pass", "") or "", getattr(app, "auto_otp_secret", "") or "")
            run, items = failed_tests.load(folder, target, [v for v in typed if len(v) >= 4]) if target else (None, [])
        except Exception:
            run, items = None, []
        if not items:
            app._toast(strings.t("ft_none"))
            return
        app.ui_safe(lambda: _Review(app, folder, run, items).show())
    app._bg(work)


class _Review:
    def __init__(self, app, folder, run, items):
        self.app, self.folder, self.run, self.items = app, folder, run, items
        self.filed = app.__dict__.setdefault("_filed_bugs", {})     # failure key -> {"key", "url"}
        self.title = _text("", 16, T.INK, True, expand=True)
        self.body = ft.Container(width=720)
        self.chat = None            # from_chat: told how it ended

    def show(self):
        self._list()
        self.app._show_dialog(ft.AlertDialog(
            modal=True, content=self.body,
            title=ft.Row([ft.Icon(ft.Icons.BUG_REPORT_OUTLINED, size=20, color=T.VIOLET), self.title,
                          ft.IconButton(ft.Icons.CLOSE, icon_size=18, icon_color=T.INK_3, tooltip=strings.t("ft_close"),
                                        on_click=lambda e: self.app._close_dialog())], spacing=10)))

    def from_chat(self, item, fields, ended):
        """The dialog with this one draft, with what Claude wrote in a chat (claude_chat_ui.py).
        ended({"key", "url", "notes"}) once it is filed, ended(None) when it is closed before."""
        self.chat = ended
        self._draft(item, fields)
        return ft.AlertDialog(modal=True, content=self.body, title=ft.Row([
            ft.Icon(ft.Icons.BUG_REPORT_OUTLINED, size=20, color=T.VIOLET), self.title], spacing=10))

    def _put(self, title, *controls):
        self.title.value = title
        self.body.content = ft.Column(list(controls), spacing=10, tight=True)
        _refresh(self.title, self.body)

    # ── the list ──────────────────────────────────────────────────────────
    def _list(self, e=None):
        when = self.run["started_at"][:16].replace("T", " ")
        self.agreed = _text("", 12)
        self._count_agreed()
        self._put(strings.t("ft_title", n=len(self.items)),
                  _text(" · ".join(x for x in (self.run["framework"], when and when + " UTC") if x), 12),
                  ft.Column([self._row(i) for i in self.items], spacing=10, height=430 if len(self.items) > 2 else None,
                            scroll=ft.ScrollMode.AUTO),
                  self.agreed)

    def _count_agreed(self):
        ok, seen = failed_tests.agreement()
        self.agreed.value = strings.t("ft_agreed", ok=ok, n=seen) if seen else strings.t("ft_agreed_none")

    def _row(self, item):
        steps, at = item["steps"], item["failed_step"]

        def choose(e):
            try:
                failed_tests.correct(item, e.control.value or "")
                self._count_agreed()
                _refresh(self.agreed)
            except OSError:
                self.app._toast(strings.t("ft_not_saved"))

        done = self.filed.get(item["key"])
        shot = screenshot_path(self.folder, item)
        buttons = [_dropdown(item["yours"] or None, [(v, strings.t("ft_" + v)) for v in
                                                     ("app_bug", "test_problem", "environment", "unknown")], choose, 230)]
        buttons[0].hint_text = strings.t("ft_your_verdict")
        buttons.append(ft.Container(expand=True))
        if shot:
            from step_review_ui import open_file
            buttons.append(ghost_btn(strings.t("ft_screenshot"), icon=ft.Icons.IMAGE_OUTLINED, on_click=lambda e: open_file(shot)))
        buttons.append(self._filed_link(done) if done else
                       ghost_btn(strings.t("ft_draft"), icon=ft.Icons.EDIT_NOTE, on_click=lambda e: self._draft(item)))
        name = item["title"] if item["title"] != "Setup" else strings.t("ft_setup")
        return _box(ft.Column([
            ft.Row([_text(name, 13.5, T.INK, True, expand=True), _chip(item["verdict"])], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.START),
            *([_text(" · ".join(x for x in (item["story_title"], item["browser"], item["data_set"]) if x), 11.5)]),
            _text(item["why"] + (" (%s)" % strings.t("ft_ai") if item["ai"] else ""), color=T.INK),
            *([_text(strings.t("ft_at_step", step=steps[at]))] if at is not None and at < len(steps) else []),
            *([_text(item["next"])] if item["next"] else []),
            ft.Row(buttons, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=6, horizontal_alignment=ft.CrossAxisAlignment.STRETCH))

    def _filed_link(self, done):
        return ft.TextButton(strings.t("ft_filed", bug=done["key"]), icon=ft.Icons.CHECK_CIRCLE_OUTLINE,
                             on_click=lambda e: self.app._open_url(done["url"]))

    # ── the draft ─────────────────────────────────────────────────────────
    def _draft(self, item, given=None):
        bug = dict(bug_report.draft(self.run, item), **(given or {}))
        app = self.app
        where = backend_setup.story_store_label(app)

        def field(key, lines=1):
            return ft.TextField(value=bug[key], label=strings.t("ft_f_" + key), text_size=12.5, multiline=lines > 1,
                                min_lines=lines, max_lines=max(lines, 8 if lines > 1 else 1), dense=True,
                                filled=True, fill_color=T.CARD_2, border_color=T.BORDER,
                                focused_border_color=T.VIOLET, border_radius=T.R)
        fields = {k: field(k, n) for k, n in (("summary", 1), ("environment", 3), ("preconditions", 2), ("steps", 3),
                                              ("expected", 2), ("actual", 3))}

        def severity(e):
            bug["severity"] = e.control.value or "Medium"
        sev = _dropdown(bug["severity"], [(s, s) for s in bug_report.SEVERITIES], severity, 180)
        sev.label = strings.t("ft_f_severity")
        picture = _screenshot_file(self.folder, item)
        attach = ft.Checkbox(value=True, label=strings.t("ft_attach"), active_color=T.VIOLET, visible=bool(picture))
        found = ft.Column([], spacing=6, tight=True)
        actions = ft.Row([], spacing=8, alignment=ft.MainAxisAlignment.END)

        def current():
            bug.update({k: f.value or "" for k, f in fields.items()})
            return bug

        def buttons(file_label=None, busy=False):
            actions.controls = [
                ghost_btn(strings.t("ft_back"), on_click=self._list, disabled=busy) if not self.chat else
                ghost_btn(strings.t("ft_close"), on_click=lambda e: app._close_dialog()) if item["key"] in self.filed else
                ghost_btn(strings.t("ch_no"), on_click=lambda e: self.chat(None), disabled=busy),
                ghost_btn(strings.t("ft_copy"), icon=ft.Icons.COPY_ALL_OUTLINED, disabled=busy,
                          on_click=lambda e: app._copy_text_to_clipboard(bug_report.to_text(current()), strings.t("ft_copied")))]
            if file_label:
                again = file_label == strings.t("ft_file_anyway")
                actions.controls.append((green_btn if again else primary_btn)(
                    file_label, disabled=busy, on_click=lambda e: press(again)))

        def press(checked):
            # One at a time, also over a dialog that was closed and opened again.
            busy = app.__dict__.setdefault("_filing_bugs", set())
            if item["key"] in busy or item["key"] in self.filed:
                return
            busy.add(item["key"])

            def work():
                try:
                    send(checked)
                finally:
                    busy.discard(item["key"])
            app._bg(work)

        def say(rows):
            found.controls = rows
            app.ui_safe(lambda: _refresh(found, actions))

        def send(checked):
            """Look for a similar open bug first; file only when there is none, or
            when the user has seen them and pressed again."""
            if not current()["summary"].strip():
                fields["summary"].error = strings.t("ft_need_summary")
                app.ui_safe(lambda: _refresh(fields["summary"]))
                return
            label = strings.t("ft_file", where=where)
            buttons(label, busy=True)
            say([_text(strings.t("ft_checking" if not checked else "ft_filing", where=where))])
            if not checked:
                try:
                    same = backend_setup.find_similar_bugs(app, bug["summary"])
                except Exception as exc:
                    # Not knowing is not "none": the user decides.
                    buttons(strings.t("ft_file_anyway"))
                    say([_box(_text(strings.t("ft_check_failed", err=str(exc)[:200]), color=T.INK), T.AMBER_SOFT, T.AMBER)])
                    return
                if same:
                    buttons(strings.t("ft_file_anyway"))
                    say([_box(ft.Column([_text(strings.t("ft_similar"), color=T.INK, bold=True)] + [
                        ft.TextButton("%s · %s (%s)" % (b["key"], b["title"][:90], b["state"]),
                                      on_click=lambda e, u=b["url"]: app._open_url(u)) for b in same[:3]],
                        spacing=2, tight=True), T.AMBER_SOFT, T.AMBER)])
                    return
                say([_text(strings.t("ft_filing", where=where))])
            out = backend_setup.file_bug(app, dict(bug), picture if attach.value else None)
            if not out["ok"]:
                buttons(label)
                say([_box(_text(strings.t("ft_file_failed", err=out["error"][:400]), color=T.INK), T.RED_SOFT, T.RED)])
                return
            self.filed[item["key"]] = {"key": out["key"], "url": out["url"]}
            if self.chat:
                self.chat({"key": out["key"], "url": out["url"], "notes": out["notes"]})
            buttons()
            say([_box(ft.Column([self._filed_link(self.filed[item["key"]])] + [
                _text(strings.t("ft_note", err=n[:200]), color=T.INK) for n in out["notes"]], spacing=4, tight=True),
                T.GREEN_SOFT, T.GREEN)])

        can = backend_setup.can_file_bugs(app)
        buttons(strings.t("ft_file", where=where) if can else None)
        self._put(strings.t("ft_draft_title"), *([_text(strings.t("ch_bug"), color=T.INK)] if self.chat else []),
                  ft.Column([ft.Container(fields["summary"], padding=ft.Padding.only(top=6)), ft.Row([sev, attach], spacing=14, vertical_alignment=ft.CrossAxisAlignment.CENTER)]
                            + [fields[k] for k in ("environment", "preconditions", "steps", "expected", "actual")],
                            spacing=12, height=400, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, scroll=ft.ScrollMode.AUTO),
                  *([] if can else [_text(strings.t("ft_copy_only"), 12)]), found, actions)
