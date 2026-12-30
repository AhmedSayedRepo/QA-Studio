"""Settings > Connect to Claude: hands the extension to Claude's app, and always
shows the steps by hand, because Claude's app doesn't register .mcpb on every PC."""
import flet as ft

import claude_link
import platform_caps
import step_review_ui
import store
import strings
import theme as T
from failures_ui import _box, _text
from ui import ghost_btn


def connect(app):
    try:
        path = claude_link.build(store.CRED_DIR)
    except OSError as ex:
        app._err(strings.t("set_claude_failed", err=str(ex)[:120]))
        return
    opened = platform_caps.opens_with_an_app(".mcpb") and step_review_ui.open_file(path)
    steps = [_text("%d. %s" % (n, strings.t("set_claude_step%d" % n)), color=T.INK) for n in (1, 2, 3, 4)]
    app._show_dialog(ft.AlertDialog(
        modal=True, scrollable=True,
        title=_text(strings.t("set_claude_title"), 16, T.INK, True),
        content=ft.Container(ft.Column([
            _text(strings.t("set_claude_opened" if opened else "set_claude_by_hand"), color=T.INK),
            *steps,
            _box(_text(path, 12, T.INK, selectable=True))], spacing=10, tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH), width=520),
        actions=[
            ghost_btn(strings.t("set_claude_copy_path"), icon=ft.Icons.COPY_ALL_OUTLINED, ignore_ro=True,
                      on_click=lambda e: app._copy_text_to_clipboard(path, strings.t("set_claude_path_copied"))),
            ghost_btn(strings.t("ft_close"), ignore_ro=True, on_click=lambda e: app._close_dialog())]))
