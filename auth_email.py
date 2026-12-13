"""Branded HTML for QA Studio's account emails (invite and admin recovery).

Same look as the Supabase "Reset password" / "Confirm signup" templates in
supabase/templates/ ("Clean" design): white card with a blue-to-purple stripe,
the QA Studio logo centred, the credentials in an outlined box. Table layout with inline styles
so it renders the same in Outlook, Gmail and Apple Mail.

The logo is the inline image engine.send_report attaches as cid:qastudio-logo.
"""
import html as _html

PAPER = "#EEF0F6"
CARD = "#FFFFFF"
INK = "#1B1A22"
INK2 = "#5F6475"
INK3 = "#9A9EAD"
LINE = "#E8E7EE"
BLUE = "#1765C3"        # logo blue
BLUE_LIGHT = "#0078D4"
PURPLE = "#5C2D91"      # logo purple
UI = "Segoe UI,Roboto,Helvetica,Arial,sans-serif"
MONO = "SFMono-Regular,Consolas,Menlo,monospace"
LOGO_CID = "qastudio-logo"


def _e(value):
    return _html.escape(str(value or ""), quote=True)


def credentials_email_html(heading, line1, line2, email_label, email, pw_label,
                           password, line3, rtl=False):
    """One account email: heading, two intro lines, an email + temporary
    password box, and a closing note. All text is HTML-escaped here."""
    direction = "rtl" if rtl else "ltr"
    return (
        "<!DOCTYPE html><html lang='en' dir='" + direction + "'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'></head>"
        "<body style='margin:0;padding:0;background:" + PAPER + ";'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' bgcolor='" + PAPER + "' "
        "style='background:" + PAPER + ";padding:32px 12px;'><tr><td align='center'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' dir='" + direction + "' "
        "bgcolor='" + CARD + "' style='max-width:520px;background:" + CARD + ";border-radius:16px;"
        "font-family:" + UI + ";color:" + INK + ";text-align:center;'>"
        # brand stripe
        "<tr><td height='6' bgcolor='" + BLUE + "' style='height:6px;line-height:6px;font-size:0;"
        "background-color:" + BLUE + ";background-image:linear-gradient(90deg," + BLUE_LIGHT + "," + PURPLE + ");"
        "border-radius:16px 16px 0 0;'>&nbsp;</td></tr>"
        # logo + wordmark
        "<tr><td align='center' style='padding:32px 32px 0 32px;'>"
        "<img src='cid:" + LOGO_CID + "' width='64' height='64' alt='QA Studio' "
        "style='display:block;border:0;outline:none;text-decoration:none;margin:0 auto;'>"
        "<div style='margin-top:10px;font-size:15px;font-weight:700;letter-spacing:.12em;color:" + BLUE + ";'>"
        "QA STUDIO</div></td></tr>"
        # heading + intro
        "<tr><td align='center' style='padding:22px 40px 0 40px;'>"
        "<h1 style='margin:0 0 10px 0;font-size:22px;line-height:1.3;font-weight:700;color:" + INK + ";'>"
        + _e(heading) + "</h1>"
        "<p style='margin:0 0 6px 0;font-size:14.5px;line-height:1.6;color:" + INK2 + ";'>" + _e(line1) + "</p>"
        "<p style='margin:0;font-size:14.5px;line-height:1.6;color:" + INK2 + ";'>" + _e(line2) + "</p>"
        "</td></tr>"
        # credentials box
        "<tr><td align='center' style='padding:24px 40px 0 40px;'>"
        "<table role='presentation' cellpadding='0' cellspacing='0' "
        "style='border:2px solid " + BLUE + ";border-radius:12px;'>"
        "<tr><td align='center' style='padding:16px 28px 2px 28px;font-size:12px;font-weight:700;"
        "letter-spacing:.08em;text-transform:uppercase;color:" + BLUE + ";'>" + _e(email_label) + "</td></tr>"
        "<tr><td align='center' style='padding:0 28px 12px 28px;font-size:15px;font-weight:700;color:" + INK + ";"
        "direction:ltr;'>" + _e(email) + "</td></tr>"
        "<tr><td align='center' style='padding:4px 28px 2px 28px;font-size:12px;font-weight:700;"
        "letter-spacing:.08em;text-transform:uppercase;color:" + BLUE + ";'>" + _e(pw_label) + "</td></tr>"
        "<tr><td align='center' style='padding:0 28px 16px 28px;font-family:" + MONO + ";font-size:22px;"
        "font-weight:700;letter-spacing:.06em;color:" + PURPLE + ";direction:ltr;'>" + _e(password) + "</td></tr>"
        "</table></td></tr>"
        # closing note
        "<tr><td align='center' style='padding:26px 40px 30px 40px;'>"
        "<p style='margin:0;font-size:12.5px;line-height:1.6;color:" + INK3 + ";'>" + _e(line3) + "</p>"
        "</td></tr>"
        "</table>"
        "</td></tr></table></body></html>"
    )
