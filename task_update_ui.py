"""The "Update" window of a Jira task in Task Manager: status, assignee, priority,
dates, estimates and logged work, as Jira itself allows them for that task."""
import re
from datetime import date

import flet as ft

import backend_setup
import platform_caps
import strings
import theme as T
from ui import ghost_btn, primary_btn, searchable_dropdown

_NONE = "-"                 # the option that stands for "no value": an empty key can't be picked
_MAIN = {"status": "tm_upd_status", "assignee": "tm_upd_assignee", "priority": "tm_upd_priority",
         "duedate": "tm_upd_due", "original_estimate": "tm_upd_estimate", "remaining_estimate": "tm_upd_remaining"}
_HOURS = ("original_estimate", "remaining_estimate", "log")


def _offered(spec):
    """Fields that can be shown with their value and saved back whole. Rich text and
    lists of versions or components can't: saving them here would lose what is there."""
    if spec["id"] in _MAIN or spec["id"] == "summary":
        return True
    if spec["id"] in ("issuetype", "parent", "project") or spec.get("adf"):
        return False
    return spec["type"] in ("string", "number", "date", "user", "option") or (
        spec["type"] == "array" and spec.get("items") == "string")


def hours(text):
    """"1.5" or "1,5" as a number; None when it is not a number of hours."""
    try:
        value = float(str(text).strip().replace(",", "."))
    except ValueError:
        return None
    return value if 0 <= value < 100000 else None


def _is_day(text):
    try:
        return bool(re.fullmatch(r"\d{4}-\d\d-\d\d", text) and date.fromisoformat(text))
    except ValueError:
        return False


def open_update(app, task, people, done):
    """people: [{"id", "name"}]. done(task) gets the task as it is in Jira after saving."""
    _Update(app, task, people, done).show()


class _Update:
    def __init__(self, app, task, people, done):
        self.app, self.task, self.people, self.done = app, task, people, done
        self.key = task["id"]
        self.specs, self.now, self.was = {}, {}, {}
        self.more = self.busy = False
        self.error = ft.Text("", size=12.5, color=T.RED, visible=False, selectable=True)
        self.body = ft.Container(width=560)

    # ── the window ────────────────────────────────────────────────────────
    def show(self):
        self.body.content = ft.Row([ft.ProgressRing(width=18, height=18, stroke_width=2),
                                    ft.Text(strings.t("tm_upd_loading"), size=12.5, color=T.INK_2)], spacing=10)
        self.save_btn = ft.Container()
        self.app._show_dialog(ft.AlertDialog(
            modal=True, content=self.body,
            title=ft.Row([ft.Icon(ft.Icons.EDIT_NOTE, size=20, color=T.VIOLET),
                          ft.Text(strings.t("tm_upd_title", id=self.key), size=16, weight=ft.FontWeight.BOLD,
                                  color=T.INK, expand=True)], spacing=10),
            actions=[ghost_btn(strings.t("tm_cancel"), on_click=lambda e: self.app._close_dialog(), ignore_ro=True),
                     self.save_btn]))
        self.app._bg(self._load)

    def _load(self):
        try:
            specs = backend_setup.get_backend(self.app).subtask_field_schema(self.key)
        except Exception as exc:                  # noqa: BLE001 - shown in the window
            self.app.ui_safe(lambda m=str(exc): self._only(m))
            return
        self.specs = {s["id"]: s for s in specs if _offered(s)}
        for fid, s in self.specs.items():
            picks = s["type"] in ("status", "user", "option", "priority")
            self.was[fid] = (_NONE if s["type"] == "status" else (s["value_id"] or _NONE)) if picks else s["value"]
        if "original_estimate" in self.specs:     # Jira keeps time for this task
            self.was["log"] = ""
        self.now = dict(self.was)
        self.app.ui_safe(self._draw if self.specs else lambda: self._only(strings.t("tm_upd_locked")))

    def _only(self, message):
        self.body.content = ft.Column([ft.Text(message, size=12.5, color=T.RED, selectable=True), self._link()],
                                      spacing=8, tight=True)
        self._refresh(self.body)

    def _link(self):
        return ft.TextButton(strings.t("tm_upd_open"), icon=ft.Icons.OPEN_IN_NEW,
                             on_click=lambda e: self.app._open_url(backend_setup.item_url(self.app, self.key)))

    @staticmethod
    def _refresh(*controls):
        for c in controls:
            try:
                c.update()
            except Exception:
                pass        # the window was closed meanwhile

    def _draw(self):
        rows = []
        if "summary" in self.specs:
            rows.append(self._field("summary"))
        narrow = platform_caps.is_mobile()
        main = [f for f in _MAIN if f in self.specs] + (["log"] if "log" in self.was else [])
        for i in range(0, len(main), 1 if narrow else 2):
            pair = [ft.Container(self._field(f), expand=True) for f in main[i:i + (1 if narrow else 2)]]
            if len(pair) == 1 and not narrow:
                pair.append(ft.Container(expand=True))
            rows.append(ft.Row(pair, spacing=14, vertical_alignment=ft.CrossAxisAlignment.START))
        others = [f for f in self.specs if f not in _MAIN and f != "summary"]
        if others and not self.more:
            rows.append(ft.TextButton(strings.t("tm_upd_more"), icon=ft.Icons.EXPAND_MORE, on_click=self._show_more))
        elif others:
            rows += [self._field(f) for f in others]
        rows += [ft.Row([ft.Text(strings.t("tm_upd_rich"), size=11.5, color=T.INK_3, expand=True), self._link()],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        room = (getattr(self.app.page, "height", None) or 900) - 300      # the title, the buttons and the margins
        self.body.content = ft.Column([
            ft.Column(rows, spacing=12, scroll=ft.ScrollMode.AUTO, tight=True,
                      height=min(500, room) if self.more or room < 460 else None),
            self.error], spacing=10, tight=True)
        self._button()
        self._refresh(self.body)

    def _show_more(self, e):
        self.more = True
        self._draw()

    def _button(self):
        self.save_btn.content = primary_btn(strings.t("tm_upd_saving" if self.busy else "tm_upd_save"), icon=ft.Icons.CHECK,
                                            on_click=self._save, disabled=self.busy)
        self._refresh(self.save_btn)

    def _name(self, fid):
        if fid == "log":
            return strings.t("tm_upd_log")
        if fid == "summary":
            return strings.t("tm_upd_summary")
        return strings.t(_MAIN[fid]) if fid in _MAIN else self.specs[fid]["name"]

    def _field(self, fid):
        spec = self.specs.get(fid) or {"type": "number", "allowed": []}

        def changed(e):
            self.now[fid] = e.control.value or ("" if not isinstance(e.control, ft.Dropdown) else _NONE)
        look = dict(text_size=13, dense=True, border_color=T.BORDER, focused_border_color=T.VIOLET, border_radius=T.R,
                    content_padding=ft.Padding.symmetric(vertical=10, horizontal=10))
        note = ""
        if spec["type"] in ("status", "user", "option", "priority"):
            if spec["type"] == "user":
                options = [(p["id"], p["name"]) for p in self.people]
            else:
                options = [(a["id"], a["label"]) for a in spec["allowed"]]
            if spec["type"] == "status":
                options.insert(0, (_NONE, spec["value"]))
            else:
                if self.was[fid] != _NONE and self.was[fid] not in dict(options):
                    options.insert(0, (self.was[fid], spec["value"]))       # someone who left, an old option
                if not spec["required"]:
                    options.insert(0, (_NONE, strings.t("tm_unassigned") if fid == "assignee" else "—"))
            make = searchable_dropdown if spec["type"] == "user" else ft.Dropdown
            control = make(value=self.now[fid], on_select=changed, expand=True,
                           options=[ft.DropdownOption(key=k, text=v) for k, v in options], **look)
            control = ft.Row([control], spacing=0)      # a dropdown only fills its width inside a row
        else:
            hint = "YYYY-MM-DD" if spec["type"] == "date" else strings.t("tm_hint_csv") if spec["type"] == "array" else None
            number = spec["type"] == "number"
            control = ft.TextField(value=self.now[fid], on_change=changed, hint_text=hint,
                                   keyboard_type=ft.KeyboardType.NUMBER if number else ft.KeyboardType.TEXT,
                                   **dict(look, content_padding=ft.Padding.symmetric(vertical=18, horizontal=10)))
            if fid == "log":
                note = strings.t("tm_upd_log_hint", h=f"{self.task.get('completed_work') or 0:g}")
        return ft.Column([ft.Text(self._name(fid), size=11.5, weight=ft.FontWeight.BOLD, color=T.INK_2), control]
                         + ([ft.Text(note, size=11, color=T.INK_3)] if note else []),
                         spacing=5, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    # ── saving ────────────────────────────────────────────────────────────
    def _say(self, message):
        self.error.value, self.error.visible = message, bool(message)
        self._refresh(self.error)

    def _wrong(self, changes):
        """What is wrong with the typed values, or ""."""
        for fid, value in changes.items():
            spec = self.specs.get(fid) or {}
            empty = value in ("", _NONE)
            if empty and (spec.get("required") or fid == "summary"):
                return strings.t("tm_upd_required", field=self._name(fid))
            if fid in _HOURS and hours(value) is None:
                return strings.t("tm_upd_number", field=self._name(fid))
            if spec.get("type") == "date" and not empty and not _is_day(value):
                return strings.t("tm_upd_date", field=self._name(fid))
        return ""

    def _save(self, e=None):
        if self.busy or getattr(self.app, "readonly", False):
            return
        changes = {f: (v or "").strip() for f, v in self.now.items() if (v or "").strip() != (self.was[f] or "").strip()}
        if "log" in changes and hours(changes["log"]) == 0:
            del changes["log"]
        wrong = self._wrong(changes) if changes else strings.t("tm_upd_none")
        self._say(wrong)
        if wrong:
            return
        self.busy = True
        self._button()
        self.app._bg(lambda: self._write(changes))

    def _write(self, changes):
        """Fields, then the log, then the status, each once: a part that was saved is not
        sent again when the next one fails and Save is pressed a second time."""
        fields = {f: hours(v) if f in _HOURS else ("" if v == _NONE else v)
                  for f, v in changes.items() if f not in ("log", "status")}
        backend = backend_setup.get_backend(self.app)
        parts = []
        if fields:
            parts.append(("tm_part_fields", list(fields), lambda: backend.update_subtask(self.key, fields)))
        if "log" in changes:
            parts.append(("tm_part_log", ["log"], lambda: backend.log_work(
                self.key, hours(changes["log"]), keep_remaining="remaining_estimate" in changes)))
        if "status" in changes:
            parts.append(("tm_part_status", ["status"], lambda: backend.update_subtask(
                self.key, {"status": changes["status"]})))
        saved, error = False, ""
        for name, ids, write in parts:
            try:
                write()
            except Exception as exc:              # noqa: BLE001 - shown in the window
                error = strings.t("tm_upd_failed", part=strings.t(name), err=str(exc)[:400])
                break
            saved = True
            for f in ids:
                if f == "log":
                    self.now[f] = ""
                else:
                    self.was[f] = self.now[f]
        if saved:
            try:
                self.task = backend.fetch_task(self.key)
            except Exception:                     # noqa: BLE001 - saved all the same
                pass

        def finish():
            self.busy = False
            if saved:
                self.done(self.task, not error)
            if error:
                self._say(error + ("\n" + strings.t("tm_upd_kept") if saved else ""))
                self._draw()
            else:
                self.app._close_dialog()
        self.app.ui_safe(finish)
