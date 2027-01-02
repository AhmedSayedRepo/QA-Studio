"""One frosted-glass look for every email QA Studio sends, and for the reports of
the projects it generates (engine._SH_GLASS is GLASS below).

Mail clients can't blur, so in an email the panels are see-through over a soft
gradient; a client that knows no rgba() keeps the first, solid colour. Tables and
inline styles only: Outlook, Gmail and Apple Mail all show them. Pure, no imports
from the app, so perf/report.py can use it too.

Text given to these helpers is escaped here. Arguments named *_html are not.
"""
import html as _html

GLASS = {
    "OUTER": ("background:#EEF4FC;background:rgba(255,255,255,.46);border:1px solid #FFFFFF;border-radius:22px;"
              "box-shadow:0 18px 50px rgba(24,40,92,.16)"),
    "PANEL": ("background:#F8FBFF;background:rgba(255,255,255,.62);border:1px solid #FFFFFF;border-radius:14px;"
              "box-shadow:0 2px 10px rgba(24,40,92,.07)"),
    "BACK_OK": "background-color:#DDF1F0;background-image:linear-gradient(135deg,#BFEFF7 0%,#D3F3E1 48%,#D9DEFB 100%)",
    "BACK_BAD": "background-color:#E6E9F5;background-image:linear-gradient(135deg,#BFEFF7 0%,#DEDDFA 48%,#FBD3DA 100%)",
    "CSS": (":root{color-scheme:light}body{min-height:100vh;--c3:#A9E8C6}body.bad{--c3:#F9B9C3}"
            "body::before{content:'';position:fixed;inset:0;z-index:-1;background:"
            "radial-gradient(520px 420px at 14% 6%,#8BE3F4,transparent 70%),"
            "radial-gradient(620px 520px at 90% 30%,#C3C6FA,transparent 70%),"
            "radial-gradient(680px 520px at 30% 102%,var(--c3),transparent 70%)}"
            ".glass{-webkit-backdrop-filter:blur(22px) saturate(1.4);backdrop-filter:blur(22px) saturate(1.4)}"
            "a:focus-visible{outline:2px solid #0B7E9B;outline-offset:2px}"
            "@media (prefers-reduced-transparency:reduce){body::before{display:none}"
            ".glass{background:#F8FBFF!important;-webkit-backdrop-filter:none;backdrop-filter:none}}"
            "@media print{body{background:#fff!important}body::before{display:none}}"),
}
OUTER, PANEL = GLASS["OUTER"], GLASS["PANEL"]
INK, INK2, INK3, LINE = "#181A24", "#4E5265", "#676B80", "#D5DCEC"
BRAND, BRAND_INK, BRAND_SOFT = "#0B7E9B", "#0B6E86", "#D6F4FB"
GREEN, GREEN_SOFT = "#1F8A52", "#E7F4ED"
RED, RED_SOFT = "#D6414A", "#FBEAEC"
AMBER, AMBER_SOFT = "#AB780C", "#F7EFD8"
GREY_SOFT = "#EFEFF3"
# Double quotes inside, because the style attributes below are single-quoted.
UI = '"Segoe UI",Roboto,Helvetica,Arial,sans-serif'
MONO = '"SFMono-Regular",Consolas,Menlo,monospace'

_TABLE = "<table role='presentation' width='100%' cellpadding='0' cellspacing='0'"

# As wide as the report that opens in the browser. Outlook for Windows ignores max-width and
# can't shrink a card to its reading pane, so it gets a fixed, somewhat smaller width.
WIDTH, WIDTH_OUTLOOK = 1040, 920
# Outlook for Windows drops the padding of an inline element: a space on both sides stands in for it.
_MSO_GAP = "<!--[if mso]>&nbsp;<![endif]-->"
# Cards, numbers and lists wrap by themselves on a narrow screen (_flow), because many phone
# mail apps drop <style>. An app that keeps it gets this too: the wrapped parts fill the line.
_PHONE = ("@media (max-width:600px){.half{width:50%!important}.third{width:33.3%!important}"
          ".whole{width:100%!important}.glass>tbody>tr>td{padding-left:16px!important;padding-right:16px!important}}")

# The sections of fold(). No script: mail filters distrust an attached page that has one.
_FOLD = ("details>summary{list-style:none;cursor:pointer;border-radius:10px;padding:8px 10px;margin:0 -10px}"
         "details>summary::-webkit-details-marker{display:none}details>summary:hover{background:rgba(255,255,255,.6)}"
         "details>summary:focus-visible{outline:2px solid #0B7E9B;outline-offset:1px}"
         "details>summary::before{content:'';display:inline-block;width:7px;height:7px;margin:0 12px 2px 3px;"
         "border-right:2px solid #676B80;border-bottom:2px solid #676B80;transform:rotate(-45deg)}"
         "details[open]>summary::before{transform:rotate(45deg);margin-bottom:4px}"
         # Printed whole, whatever is folded.
         "@media print{details::details-content{content-visibility:visible!important;display:block!important}}")


def esc(value):
    return _html.escape(str("" if value is None else value), quote=True)


def page(rows_html, width=WIDTH, bad=False, title="QA Studio", preheader_html="", rtl=False, email=True):
    """The whole document: gradient, glass card, and rows_html (<tr>s of one cell) in it.
    email=False is for a page opened in a browser, which draws a richer background itself
    and can hold fold()s."""
    back = GLASS["BACK_BAD" if bad else "BACK_OK"]
    way = "rtl" if rtl else "ltr"
    return (
        f"<!doctype html><html lang='en' dir='{way}'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{esc(title)}</title>"
        # In a mail client the table carries the gradient, down to the end of a short message.
        f"<style>{GLASS['CSS']}{'body::before{display:none}body>table{height:100vh}' if email else _FOLD}</style>"
        # On its own: an app that refuses the block above may still take this one.
        f"<style>{_PHONE}</style></head>"
        f"<body class='{'bad' if bad else 'ok'}' style='margin:0;padding:0;{back};-webkit-text-size-adjust:100%'>\n"
        f"{preheader_html}"
        f"{_TABLE} style='{back + ';' if email else ''}padding:24px 6px'><tr><td align='center' valign='top'>"
        # Desktop Outlook ignores max-width: it gets a table of a fixed width around the card.
        f"<!--[if mso]><table role='presentation' width='{min(width, WIDTH_OUTLOOK)}' align='center'><tr><td><![endif]-->"
        # Fixed layout: a wide table scrolls inside its own panel, it can't push the card off a phone.
        f"<table class='glass' role='presentation' width='100%' cellpadding='0' cellspacing='0' dir='{way}' "
        f"style='width:100%;max-width:{width}px;table-layout:fixed;{OUTER};font-family:{UI};color:{INK}'>"
        f"{rows_html}</table>"
        "<!--[if mso]></td></tr></table><![endif]-->"
        "</td></tr></table></body></html>")


def masthead(kind, right_html="", logo_html=""):
    """Logo, "QA Studio", what the email is, and a date or a badge on the right."""
    logo = f"<td width='44' valign='middle' style='padding-right:12px'>{logo_html}</td>" if logo_html else ""
    return (f"<tr><td style='padding:22px 28px;border-bottom:1px solid {LINE}'>{_TABLE}><tr>{logo}"
            f"<td valign='middle'><div style='font-size:18px;font-weight:700;color:{INK}'>QA Studio</div>"
            f"<div style='font-size:12.5px;color:{INK2};margin-top:2px'>{esc(kind)}</div></td>"
            f"<td valign='middle' align='right' style='font-size:12.5px;color:{INK2}'>{right_html}</td>"
            "</tr></table></td></tr>")


def pill(text, fg=BRAND_INK, bg=BRAND_SOFT):
    return (f"<span style='display:inline-block;padding:3px 10px;border-radius:11px;font-size:12px;font-weight:700;"
            f"color:{fg};background:{bg}'>{_MSO_GAP}{esc(text)}{_MSO_GAP}</span>")


def status_colors(state):
    """(text, background) of a story or task status."""
    s = (state or "").lower()
    # The families of sprint_titles.status_dot_color, in tones that read on a light page.
    for names, colors in (
            (("done", "closed", "completed", "resolved", "accepted"), (GREEN, GREEN_SOFT)),
            (("released",), ("#0F766E", "#D9F2EE")),
            (("active", "in progress", "committed", "doing", "in development"), (BRAND_INK, BRAND_SOFT)),
            (("new", "to do", "proposed", "open"), ("#4F56C9", "#E6E8FC")),
            (("in qa", "testing", "in test", "in review", "code review"), ("#6D43C9", "#EDE7FB")),
            (("in uat", "uat"), ("#2563C9", "#E0EBFD")),
            (("dropped", "rejected", "won't fix", "cancelled", "canceled", "removed"), (RED, RED_SOFT)),
            (("reopened", "re-opened"), ("#B42B76", "#FBE4F0"))):
        if s in names:
            return colors
    return (INK2, "#E4E8F0")


def hero(title_html, sub_html="", pill_html="", color=INK):
    return (f"<tr><td style='padding:22px 28px 0'>{pill_html}"
            f"<div style='font-size:24px;font-weight:700;letter-spacing:-.3px;line-height:1.25;color:{color};"
            f"margin-top:{10 if pill_html else 0}px;word-break:break-word'>{title_html}</div>"
            + (f"<div style='font-size:13.5px;color:{INK2};margin-top:4px;line-height:1.5'>{sub_html}</div>"
               if sub_html else "") + "</td></tr>")


def panel(inner_html, pad="4px 12px"):
    # A cell, not a padded div: in Outlook for Windows a full-width table inside a padded
    # div sticks out of it.
    return (f"{_TABLE} style='{PANEL};table-layout:fixed'><tr><td style='padding:{pad}'>{inner_html}"
            "</td></tr></table>")


def _flow(items, per_row, least, phone, css=""):
    """Blocks side by side, per_row on a wide screen and as many as fit on a narrow one: none
    gets narrower than `least` px. No media query, since many phone mail apps drop them."""
    share = int(1000 / per_row) / 10
    return ("<div style='font-size:0;text-align:center'>" + "".join(
        f"<div class='{phone}' style='display:inline-block;vertical-align:top;width:{share}%;min-width:{least}px;{css}'>"
        f"{item}</div>" for item in items) + "</div>")


def _outlook_or(outlook_html, html):
    """Outlook for Windows knows no inline-block: it gets a table, everyone else html."""
    return f"<!--[if mso]>{outlook_html}<![endif]--><!--[if !mso]><!-->{html}<!--<![endif]-->"


def cards(items):
    """[(label, number, colour, background)] as a card each, the number above its label,
    in even rows; two in a row on a phone."""
    n = len(items)
    if not n:
        return ""
    per_row = max(4, n) if n <= 6 else -(-n // -(-n // 6))

    def inside(label, number, color):
        return (f"<div style='font-size:22px;line-height:26px;font-weight:700;color:{color}'>{esc(number)}</div>"
                f"<div style='font-size:13px;line-height:17px;font-weight:600;color:{INK2}'>{esc(label)}</div>")
    gap = "<td width='8' style='width:8px;font-size:0;line-height:0'>&nbsp;</td>"
    table_ = ""
    for start in range(0, n, per_row):
        if start:
            table_ += (f"<tr class='gap'><td colspan='{2 * per_row - 1}' height='8' "
                       "style='height:8px;font-size:0;line-height:8px'>&nbsp;</td></tr>")
        row = list(items[start:start + per_row])
        table_ += "<tr>" + gap.join(
            f"<td class='card' align='center' valign='middle' width='{100 // per_row}%' bgcolor='{back}' "
            f"style='background:{back};border:1px solid #FFFFFF;padding:12px 8px'>{inside(label, number, color)}</td>"
            for label, number, color, back in row)
        table_ += (gap + f"<td width='{100 // per_row}%' style='font-size:0'>&nbsp;</td>") * (per_row - len(row)) + "</tr>"
    return _outlook_or(f"{_TABLE} style='table-layout:fixed'>{table_}</table>", _flow(
        [f"<div style='margin:0 4px 8px;background:{back};border:1px solid #FFFFFF;border-radius:12px;padding:12px 6px'>"
         f"{inside(label, number, color)}</div>" for label, number, color, back in items], per_row, 140, "half"))


def metrics(cells):
    """[(label, value, colour, note)] as a strip of numbers; six or more take two rows.
    Four or more wrap on a phone."""
    per_row = len(cells) if len(cells) <= 5 else (len(cells) + 1) // 2

    def inside(label, value, color, note):
        size = 22 if len(str(value)) < 5 else 17 if len(str(value)) < 9 else 14
        return (f"<div style='font-size:{size}px;line-height:26px;font-weight:700;color:{color}'>{esc(value)}</div>"
                f"<div style='font-size:12px;line-height:16px;color:{INK3}'>{esc(label)}</div>"
                + (f"<div style='font-size:12px;line-height:16px;color:{INK3}'>{esc(note)}</div>" if note else ""))
    out = ""
    for start in range(0, len(cells), max(1, per_row)):
        row = list(cells[start:start + per_row])
        row += [None] * (per_row - len(row))
        out += "<tr>"
        for i, cell in enumerate(row):
            edge = (f"border-left:1px solid {LINE};" if i else "") + (f"border-top:1px solid {LINE};" if start else "")
            out += (f"<td style='{edge}font-size:0'>&nbsp;</td>" if cell is None else
                    f"<td align='center' valign='top' width='{100 // per_row}%' style='{edge}padding:12px 4px'>"
                    f"{inside(*cell)}</td>")
        out += "</tr>"
    strip = f"{_TABLE} style='{PANEL};table-layout:fixed'>{out}</table>"
    if len(cells) < 4:
        return strip
    least, phone = (120, "half") if len(cells) == 4 else (90, "third")
    return _outlook_or(strip, panel(_flow(
        [f"<div style='padding:8px 4px'>{inside(*cell)}</div>" for cell in cells], per_row, least, phone), "4px"))


def section(title, inner_html, count=None, desc="", aside_html=""):
    number = f" <span style='font-weight:400;color:{INK3}'>{esc(count)}</span>" if count is not None else ""
    head = f"<div style='font-size:15px;font-weight:700;color:{INK}'>{esc(title)}{number}</div>"
    if aside_html:
        head = f"{_TABLE}><tr><td>{head}</td><td align='right'>{aside_html}</td></tr></table>"
    note = f"<div style='font-size:13px;color:{INK2};line-height:1.5;margin-top:3px'>{esc(desc)}</div>" if desc else ""
    return (f"<tr><td style='padding:22px 28px 0'>{head}{note}"
            f"<div style='margin-top:8px'>{inner_html}</div></td></tr>")


def fold(title_html, inner_html, count=None, opened=True):
    """section() that opens and closes by its title. For a page in a browser only
    (page(email=False)): mail apps can't fold."""
    number = f" <span style='font-weight:400;color:{INK3}'>{esc(count)}</span>" if count is not None else ""
    return (f"<tr><td style='padding:10px 28px 0'><details{' open' if opened else ''}>"
            f"<summary style='font-size:15px;font-weight:700;color:{INK}'>{title_html}{number}</summary>"
            f"<div style='margin-top:8px'>{inner_html}</div></details></td></tr>")


def more(count, where):
    """"… and 12 more, see the attached file" under a list that was cut; "" when nothing was."""
    return (f"<div style='font-size:12.5px;color:{INK3};margin-top:8px'>&hellip; and {int(count)} more, {esc(where)}</div>"
            if count > 0 else "")


def button(text, url):
    # The cell carries the colour and, for Outlook for Windows, the padding.
    return ("<tr><td style='padding:20px 28px 0'><table role='presentation' cellpadding='0' cellspacing='0'><tr>"
            f"<td bgcolor='{BRAND}' style='background:{BRAND};border-radius:11px;mso-padding-alt:11px 20px'>"
            f"<a href='{esc(url)}' style='display:inline-block;color:#FFFFFF;text-decoration:none;font-size:14px;"
            f"font-weight:700;padding:11px 20px'>{esc(text)} &rarr;</a></td></tr></table></td></tr>")


def listing(columns, rows, main=50):
    """A table whose first column is the long one (a title), taking `main` percent. On a phone
    the other columns go under it, so none is cut off: see _flow.
    columns: first its title, then (title, align, width%) of the others. rows: [main_html,
    cell_html, ...], or a string, which is a line of its own (a group's name)."""
    title, others = columns[0], columns[1:]

    def line(first_html, cells, pad, top, head=""):
        right = "".join(
            f"<td align='{a}' valign='top' width='{w}%' style='padding:0 3px;{head or f'font-size:13px;color:{INK}'};"
            f"word-break:break-word'>{c}</td>" for c, (_, a, w) in zip(cells, others))
        return (f"<tr><td style='padding:{pad};{top}font-size:0'>"
                f"<!--[if mso]>{_TABLE}><tr><td width='{main}%' valign='top'><![endif]-->"
                f"<div class='whole' style='display:inline-block;vertical-align:top;width:{main}%;min-width:236px'>"
                f"<div style='padding:0 3px 3px;{head or f'font-size:13px;color:{INK}'};word-break:break-word'>{first_html}</div></div>"
                f"<!--[if mso]></td><td width='{100 - main}%' valign='top'><![endif]-->"
                f"<div class='whole' style='display:inline-block;vertical-align:top;width:{100 - main}%;min-width:236px'>"
                f"{_TABLE} style='table-layout:fixed'><tr>{right}</tr></table></div>"
                "<!--[if mso]></td></tr></table><![endif]--></td></tr>")
    border = f"border-top:1px solid {LINE};"
    out = line(esc(title), [esc(t) for t, _, _ in others], "8px 0", "", f"font-size:12px;font-weight:600;color:{INK3}")
    for row in rows:
        out += (f"<tr><td style='padding:9px 3px;{border}font-size:13px;font-weight:700;color:{BRAND_INK};"
                f"background:#E6F6FA;background:rgba(214,244,251,.55)'>{row}</td></tr>" if isinstance(row, str)
                else line(row[0], row[1:], "9px 0", border))
    return panel(f"{_TABLE} style='table-layout:fixed'>{out}</table>", "4px 8px")


def tint(inner_html, color=INK2, strong=False):
    """A cell of listing() in another colour or weight."""
    return f"<span style='color:{color}{';font-weight:700' if strong else ''}'>{inner_html}</span>"


def footer(inner_html):
    return (f"<tr><td style='padding:22px 28px 24px'><div style='border-top:1px solid {LINE};padding-top:14px;"
            f"font-size:12.5px;color:{INK3};line-height:1.6'>{inner_html}</div></td></tr>")
