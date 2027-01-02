"""Arabic text in the PDF exports.

reportlab draws characters in the order it gets them, left to right, each in its
isolated form. So every text that can be Arabic goes through this module: it joins
the letters (arabic_reshaper), puts them in reading order (python-bidi) and, for
text that wraps, cuts the lines BEFORE reordering, or the last words would end up
on the first line.
"""
import importlib
import os
import subprocess
import sys
import threading
import unicodedata
from xml.sax.saxutils import escape

_FONT = None
_RESHAPER = None
_LOCK = threading.Lock()
PACKAGES = ("arabic-reshaper==3.2.0", "python-bidi==0.7.0")      # as in requirements.txt


def pdf_font():
    """Register an Arabic-capable TTF for reportlab ONCE and return its name.
    reportlab's built-in fonts have no Arabic glyphs, so Arabic story titles
    rendered as blank — making the PDF look empty. Falls back to Helvetica
    (Latin-only) if no suitable font is found."""
    global _FONT
    if _FONT is not None:
        return _FONT
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        for fp in (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\tahoma.ttf",
                   r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\ARIALUNI.TTF",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if os.path.exists(fp):
                pdfmetrics.registerFont(TTFont("PlanFont", fp))
                _FONT = "PlanFont"
                return _FONT
    except Exception:
        pass
    _FONT = "Helvetica"
    return _FONT


class RtlText(str):
    """A cell whose text reads right to left, so its column can align it right."""


def _has_arabic(s):
    return any("\u0600" <= c <= "\u06ff" for c in s)


def is_rtl(s):
    """The first letter decides the direction, as everywhere else in the app."""
    for c in s:
        kind = unicodedata.bidirectional(c)
        if kind in ("R", "AL"):
            return True
        if kind == "L":
            return False
    return False


def _ready():
    """The reshaper, or None. An app folder updated by `git pull` doesn't get new
    packages, so the first Arabic PDF installs them (as business_rules does for PDFs).
    Tried once: offline, the text stays as it is and the export still works."""
    global _RESHAPER
    with _LOCK:
        if _RESHAPER is None:
            try:
                _RESHAPER = _load()
            except ImportError:
                _RESHAPER = _install() or False
    return _RESHAPER or None


def _load():
    import arabic_reshaper
    import bidi.algorithm  # noqa: F401
    # The one-glyph form of the word Allah is missing from some fonts.
    return arabic_reshaper.ArabicReshaper({"ARABIC LIGATURE ALLAH": False})


def _install():
    if getattr(sys, "frozen", False) or sys.platform not in ("win32", "darwin", "linux"):
        return None
    try:
        subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", *PACKAGES],
                       check=True, capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        importlib.invalidate_caches()
        return _load()
    except Exception:
        return None


def _order(s, rtl):
    from bidi.algorithm import get_display
    return get_display(s, base_dir="R" if rtl else "L")


def text(s):
    """One line of text, ready to be drawn."""
    s = "" if s is None else str(s)
    shaper = _has_arabic(s) and _ready()
    if not shaper:
        return s
    rtl = is_rtl(s)
    out = _order(shaper.reshape(s), rtl)
    return RtlText(out) if rtl else out


def paragraph(s, style, width):
    """A Paragraph of plain text (never markup) that may wrap inside `width` points."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.platypus import Paragraph
    s = "" if s is None else str(s)
    shaper = _has_arabic(s) and _ready()
    if not shaper:
        return Paragraph(escape(s), style)
    rtl = is_rtl(s)
    lines = [""]
    for word in shaper.reshape(s).split():
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and stringWidth(longer, style.fontName, style.fontSize) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    markup = "<br/>".join(escape(_order(line, rtl)) for line in lines)
    if rtl and style.alignment == 0:            # left becomes right; centered stays
        style = ParagraphStyle(style.name + "-rtl", parent=style, alignment=2)
    return Paragraph(markup, style)


def rtl_cells(data):
    """TableStyle commands that align every right-to-left cell of `data` right."""
    return [("ALIGN", (c, r), (c, r), "RIGHT")
            for r, row in enumerate(data) for c, cell in enumerate(row)
            if isinstance(cell, RtlText)]
