"""The fields for a sign-in code that the site sends by email or SMS: in the
Automation screen's two-factor section and in the Explore dialog."""
import flet as ft

import sign_in_code
import sign_in_mail
import strings
import theme as T
from ui import ghost_btn


def message_fields(app, field):
    """field(label, attr, hint, password): a text field that keeps app.<attr>."""
    said = ft.Text("", size=11.5, visible=False, selectable=True)

    def say(text, color):
        said.value, said.color, said.visible = text, color, True
        try:
            said.update()
        except Exception:
            pass

    def check(e):
        got = sign_in_code.settings(app)
        if not (got["mail_user"] and got["mail_pass"]):
            say(strings.t("mc_need"), T.RED)
            return
        say(strings.t("mc_testing"), T.INK_3)

        def work():
            try:
                sign_in_mail.Mailbox(got["mail_user"], got["mail_pass"], got["mail_host"]).mark()
                told = strings.t("mc_ok"), T.GREEN
            except sign_in_mail.MailProblem as exc:
                told = strings.t("sx_code_mailbox", err=str(exc)), T.RED
            app.ui_safe(lambda: say(*told))
        app._bg(work)

    def note(key):
        return ft.Text(strings.t(key), size=11, color=T.INK_3, weight=ft.FontWeight.W_500)
    return ft.Column([
        field(strings.t("mc_user"), "auto_mail_user", "qa.codes@example.com", False),
        field(strings.t("mc_pass"), "auto_mail_pass", "", True),
        field(strings.t("mc_host"), "auto_mail_host", "imap.example.com", False),
        note("mc_mail_note"),
        ft.Row([ghost_btn(strings.t("mc_test"), icon=ft.Icons.MARK_EMAIL_READ_OUTLINED, on_click=check)]),
        said,
        field(strings.t("mc_sms"), "auto_sms_code", "123456", False),
        note("mc_sms_note"),
    ], spacing=8, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
