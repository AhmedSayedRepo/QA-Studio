"""Settings > Claude on your phone: turn it on, the key and the steps, turn it off."""
import flet as ft

import claude_phone
import strings
import theme as T
from failures_ui import _box, _text
from ui import danger_btn, ghost_btn


def open_dialog(app):
    on = claude_phone.is_on(app.creds)
    actions = [ghost_btn(strings.t("ft_close"), ignore_ro=True, on_click=lambda e: app._close_dialog())]
    if on:
        actions += [danger_btn(strings.t("set_phone_off"), on_click=lambda e: _off(app)),
                    ghost_btn(strings.t("set_phone_send"), on_click=lambda e: _send(app)),
                    ghost_btn(strings.t("set_phone_new_key"), on_click=lambda e: _connect(app))]
    else:
        actions.append(ghost_btn(strings.t("set_phone_on"), on_click=lambda e: _connect(app)))
    _show(app, [_text(strings.t("set_phone_is_on" if on else "set_phone_what"), color=T.INK),
                _text(strings.t("set_phone_leaves"))], actions)


def _show(app, controls, actions):
    app._show_dialog(ft.AlertDialog(
        modal=True, scrollable=True, title=_text(strings.t("set_phone_title"), 16, T.INK, True),
        content=ft.Container(ft.Column(controls, spacing=10, tight=True,
                                       horizontal_alignment=ft.CrossAxisAlignment.STRETCH), width=520),
        actions=actions))


def _failed(app, exc):
    said = str(exc) if isinstance(exc, claude_phone.Failed) else type(exc).__name__
    app._err(strings.t("set_phone_failed", err=said))


def _connect(app):
    def work():
        try:
            key = claude_phone.connect(app.creds)
        except Exception as exc:        # noqa: BLE001
            _failed(app, exc)
            return
        app.ui_safe(lambda: _show_key(app, key))
        try:                            # the key is already shown: this can be repeated
            claude_phone.send(app.creds.get("auto_local_path"), app.creds, _typed(app))
        except Exception as exc:        # noqa: BLE001
            _failed(app, exc)
    app._close_dialog()
    app._bg(work)


def _show_key(app, key):
    def copy(value, label):
        return ghost_btn(strings.t(label), icon=ft.Icons.COPY_ALL_OUTLINED, ignore_ro=True,
                         on_click=lambda e: app._copy_text_to_clipboard(value, strings.t("set_phone_copied")))
    _show(app, [*(_text("%d. %s" % (n, strings.t("set_phone_step%d" % n)), color=T.INK) for n in (1, 2, 3, 4)),
                _box(_text(claude_phone.url(), 12, T.INK, selectable=True)),
                _box(_text(key, 12, T.INK, selectable=True)),
                _text(strings.t("set_phone_once"))],
          [copy(claude_phone.url(), "set_phone_copy_url"), copy(key, "set_phone_copy_key"),
           ghost_btn(strings.t("ft_close"), ignore_ro=True, on_click=lambda e: app._close_dialog())])


def _send(app):
    def work():
        try:
            sent = claude_phone.send(app.creds.get("auto_local_path"), app.creds, _typed(app))
        except Exception as exc:        # noqa: BLE001
            _failed(app, exc)
            return
        app._toast(strings.t("set_phone_sent" if sent else "set_phone_no_run"))
    app._close_dialog()
    app._bg(work)


def _off(app):
    def work():
        try:
            claude_phone.disconnect(app.creds)
        except Exception as exc:        # noqa: BLE001
            _failed(app, exc)
            return
        app._toast(strings.t("set_phone_is_off"))
    app._close_dialog()
    app._bg(work)


def _typed(app):
    """Site secrets typed in this session, which may not be saved."""
    values = (getattr(app, "auto_login_pass", "") or "", getattr(app, "auto_otp_secret", "") or "")
    return tuple(v for v in values if len(v) >= 4)
