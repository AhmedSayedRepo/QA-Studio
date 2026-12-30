"""Branded HTML for QA Studio's account emails (invite and admin recovery).

Same look as every other email (email_style) and as the Supabase "Reset password"
and "Confirm signup" templates in supabase/templates/. The logo is the inline image
engine.send_report attaches as cid:qastudio-logo.
"""
import email_style as S

PURPLE = "#5C2D91"      # logo purple
LOGO_CID = "qastudio-logo"


def credentials_email_html(heading, line1, line2, email_label, email, pw_label,
                           password, line3, rtl=False):
    """One account email: heading, two intro lines, an email + temporary
    password box, and a closing note. All text is HTML-escaped here."""
    def field(label, value, style):
        return (f"<div style='font-size:12.5px;color:{S.INK3};margin-top:8px'>{S.esc(label)}</div>"
                f"<div dir='ltr' style='word-break:break-all;{style}'>{S.esc(value)}</div>")

    return S.page(
        "<tr><td align='center' style='padding:30px 28px 0'>"
        f"<img src='cid:{LOGO_CID}' width='64' height='64' alt='' style='display:block;border:0;margin:0 auto'>"
        f"<div style='margin-top:8px;font-size:18px;font-weight:700;color:{S.INK}'>QA Studio</div>"
        f"<h1 style='margin:20px 0 8px;font-size:24px;line-height:1.3;font-weight:700;color:{S.INK}'>{S.esc(heading)}</h1>"
        f"<p style='margin:0 0 6px;font-size:14.5px;line-height:1.6;color:{S.INK2}'>{S.esc(line1)}</p>"
        f"<p style='margin:0;font-size:14.5px;line-height:1.6;color:{S.INK2}'>{S.esc(line2)}</p></td></tr>"
        "<tr><td align='center' style='padding:20px 28px 0'>"
        + S.panel(field(email_label, email, f"font-size:15px;font-weight:700;color:{S.INK}")
                  + field(pw_label, password, f"font-family:{S.MONO};font-size:22px;font-weight:700;"
                                              f"letter-spacing:.06em;color:{PURPLE}"), "8px 20px 16px")
        + "</td></tr>"
        f"<tr><td align='center' style='padding:20px 28px 28px;font-size:13px;line-height:1.6;color:{S.INK3}'>"
        f"{S.esc(line3)}</td></tr>", width=520, rtl=rtl)
