"""One look for every Excel file QA Studio exports or attaches to an email, in the
colours of its emails and reports (email_style).

Only the look: except save_list, no function here writes, moves or renames a value,
because people and other tools read these sheets by their cells. openpyxl is imported when it is used,
like in the exporters, so the app starts without it.
"""
import email_style as S
import strings

FONT = "Segoe UI"
SIZE = 10
NUMBER, HOURS, MONEY = "#,##0", "#,##0.0#", "#,##0.0000"
DATE = "yyyy-mm-dd hh:mm"
# No amber: on a small filled cell it reads as orange.
PRIORITY = {1: (S.RED, S.RED_SOFT), 2: ("#6D43C9", "#EDE7FB"), 3: (S.INK2, "#E4E8F0"), 4: (S.GREEN, S.GREEN_SOFT)}


def _arabic(value):
    import engine as E
    return E._starts_rtl(value)


def _font(color=S.INK, bold=False, size=SIZE, **more):
    from openpyxl.styles import Font
    return Font(name=FONT, size=size, bold=bold, color=color.lstrip("#"), **more)


def _fill(color):
    from openpyxl.styles import PatternFill
    return PatternFill("solid", fgColor=color.lstrip("#"))


def _side(color=S.LINE, style="thin"):
    from openpyxl.styles import Side
    return Side(style=style, color=color.lstrip("#"))


def _align(ws, value, kind="text", wrap=False, indent=1):
    """Text starts on the side the sheet is read from, Arabic text always on the right;
    numbers end on the other side."""
    from openpyxl.styles import Alignment
    arabic, rtl = _arabic(value), bool(ws.sheet_view.rightToLeft)
    side = ("center" if kind == "center" else ("left" if rtl else "right") if kind == "number"
            else "right" if arabic or rtl else "left")
    return Alignment(horizontal=side, vertical="center", wrap_text=wrap, indent=0 if kind == "center" else indent,
                     readingOrder=2 if arabic else 1)


def start(ws):
    """Call on the empty sheet: the other functions follow the side it is read from."""
    ws.sheet_view.rightToLeft = strings.ui_is_rtl()
    ws.sheet_view.showGridLines = False
    ws.parent.properties.creator = "QA Studio"


def info(ws, last_row, columns):
    """The label and value rows above the table, in A and B."""
    for r in range(1, last_row + 1):
        for c in range(1, columns + 1):
            ws.cell(r, c).fill = _fill("#F1F6FB")
        label, value = ws.cell(r, 1), ws.cell(r, 2)
        label.font, value.font = _font(S.INK2, bold=True), _font(bold=r == 1)
        label.alignment, value.alignment = _align(ws, label.value), _align(ws, value.value)


def header(ws, row, kinds):
    """The heading row of a table. kinds: "text", "number" or "center" for each column."""
    for c, kind in enumerate(kinds, 1):
        cell = ws.cell(row, c)
        cell.font, cell.fill = _font("#FFFFFF", bold=True), _fill(S.BRAND_INK)
        # The filter's arrow sits on the side where a number's heading ends.
        cell.alignment = _align(ws, cell.value, kind, wrap=True, indent=3 if kind == "number" else 1)
    ws.row_dimensions[row].height = 26


def body(ws, row, kinds, formats=None, muted=()):
    """A row of the table. formats: {column: number format}; muted: columns in grey."""
    from openpyxl.styles import Border
    for c, kind in enumerate(kinds, 1):
        cell = ws.cell(row, c)
        cell.font = _font(S.INK2 if c in muted else S.INK)
        cell.border = Border(bottom=_side())
        cell.alignment = _align(ws, cell.value, kind, wrap=kind == "text")
        if (formats or {}).get(c) and isinstance(cell.value, (int, float)):
            cell.number_format = formats[c]


def chip(cell, colors):
    """A status or a priority as a coloured cell, like its pill in the emails."""
    from openpyxl.styles import Border
    if cell.value in (None, ""):
        return
    white = _side("#FFFFFF", "medium")
    cell.font, cell.fill = _font(colors[0], bold=True), _fill(colors[1])
    cell.border = Border(left=white, right=white, bottom=_side())


def link(cell, url):
    if url:
        cell.hyperlink = url
        cell.font = _font(S.BRAND_INK, bold=True, underline="single")


def band(ws, row, columns):
    """The name of a group, over its rows."""
    for c in range(1, columns + 1):
        ws.cell(row, c).fill = _fill(S.BRAND_SOFT)
    ws.cell(row, 1).font = _font(S.BRAND_INK, bold=True)
    ws.cell(row, 1).alignment = _align(ws, ws.cell(row, 1).value)


def total(ws, row, kinds, formats=None):
    from openpyxl.styles import Border
    body(ws, row, kinds, formats)
    for c in range(1, len(kinds) + 1):
        cell = ws.cell(row, c)
        cell.font, cell.fill = _font(S.BRAND_INK, bold=True), _fill("#F1F6FB")
        cell.border = Border(top=_side(S.BRAND_INK, "medium"))


def heading(ws, cell):
    cell.font, cell.alignment = _font(S.BRAND_INK, bold=True, size=12), _align(ws, cell.value)


def note(ws, cell):
    cell.font, cell.alignment = _font(S.INK2, italic=True), _align(ws, cell.value)


def finish(ws, header_row, last_row, limits):
    """Widths by content, the headings kept in view, a filter on the table (not on its
    total) and a page that prints one table wide. limits: [(narrowest, widest)] by column."""
    from math import ceil
    from openpyxl.utils import get_column_letter as letter
    from openpyxl.worksheet.properties import PageSetupProperties
    widths = []
    for c, (low, high) in enumerate(limits, 1):
        # Above the table only the labels count: a long value runs over the empty cells beside it.
        cells = [ws.cell(r, c) for r in range(1 if c == 1 else header_row, ws.max_row + 1)]
        longest = max((len(str(x.value)) + (2 + max(1, int(x.alignment.indent)) if x.row == header_row else 0) for x in cells
                       if x.value is not None and (x.row < header_row or x.alignment.wrap_text or x.alignment.horizontal == "center"
                                                   or isinstance(x.value, (int, float)))), default=0)
        widths.append(min(high, max(low, longest * 1.1 + 3)))
        ws.column_dimensions[letter(c)].width = widths[-1]
    last = letter(len(limits))
    for r in range(1, header_row):
        # Too long for the whole line, such as the names of a big team: several lines of it.
        value, room = str(ws.cell(r, 2).value or ""), sum(widths[1:]) * .85
        if len(value) > room:
            ws.merge_cells(f"B{r}:{last}{r}")
            ws.cell(r, 2).alignment = _align(ws, value, wrap=True)
            ws.row_dimensions[r].height = 15 * ceil(len(value) / room)
    ws.freeze_panes = f"A{header_row + 1}"
    if last_row > header_row:
        ws.auto_filter.ref = f"A{header_row}:{last}{last_row}"
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
    ws.print_title_rows = f"{header_row}:{header_row}"
    ws.oddFooter.center.text = "&P / &N"


def utc(stamp):
    """An ISO time as the date Excel can sort and filter, in UTC; any other text as it is."""
    from datetime import datetime, timezone
    try:
        when = datetime.fromisoformat(str(stamp or "").replace("Z", "+00:00"))
    except ValueError:
        return str(stamp)
    if when.tzinfo:
        when = when.astimezone(timezone.utc)
    return when.replace(tzinfo=None, microsecond=0)


def save_list(path, title, columns, rows, chips=None):
    """A workbook of one plain list. columns: [(heading, kind, (narrowest, widest))];
    chips: {column: function that gives the colours of a value, or None}."""
    from datetime import datetime
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    import engine as E
    wb = Workbook()
    ws = wb.active
    ws.title = title
    start(ws)
    kinds = [kind for _, kind, _ in columns]
    for c, (name, _, _) in enumerate(columns, 1):
        ws.cell(1, c, name)
    header(ws, 1, kinds)
    for r, row in enumerate(rows, 2):
        for c, value in enumerate(row, 1):
            # Excel can't hold control characters, and no one sees them in a name.
            ws.cell(r, c, ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value)
        body(ws, r, kinds)
        for c, value in enumerate(row, 1):
            if isinstance(value, datetime):
                ws.cell(r, c).number_format = DATE
        for c, colors in (chips or {}).items():
            pair = colors(ws.cell(r, c).value)
            if pair:
                chip(ws.cell(r, c), pair)
    finish(ws, 1, len(rows) + 1, [limits for _, _, limits in columns])
    E.xlsx_literal_strings(wb)          # names are self-chosen: they must never become formulas
    wb.save(path)
    return path
