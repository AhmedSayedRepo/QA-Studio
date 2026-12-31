"""glass.py: the glass look of the app shell and dialogs.

One ready-made soft picture sits behind everything and the surfaces on top are
see-through (tokens in theme.py). Real blur is used only where sharp content
passes behind a surface: the top bar and dialogs.
"""
import base64

import flet as ft
import theme as T
from glass_assets import BACKDROP_B64

_PICTURES = {mode: base64.b64decode(data) for mode, data in BACKDROP_B64.items()}


def on_backdrop(content):
    """`content` filling a Stack that has the current mode's backdrop under it."""
    fill = dict(left=0, top=0, right=0, bottom=0)
    return ft.Stack([
        ft.Image(src=_PICTURES[T.MODE], fit=ft.BoxFit.COVER, gapless_playback=True,
                 exclude_from_semantics=True, **fill),
        ft.Container(content, **fill),
    ], expand=True)


def _width_of(control):
    """The width a dialog's content asks for, through its wrappers."""
    while control is not None:
        width = getattr(control, "width", None)
        if isinstance(width, (int, float)):
            return width
        control = getattr(control, "content", None)
    return None


def frost(dlg, side=26, top=24, bottom=22):
    """Turn an AlertDialog into a frosted panel. AlertDialog can't blur what is
    behind it, so its title, content and actions move into one blurred
    Container. Can be called again after a dialog gets new content/actions."""
    title, body, actions = dlg.title, dlg.content, list(dlg.actions or [])
    if isinstance(title, str):
        title = ft.Text(title, size=16, weight=ft.FontWeight.W_800, color=T.INK)
    if title is None:
        title = getattr(dlg, "_qa_title", None)
    dlg._qa_title = title
    parts = []
    if title is not None:
        parts.append(ft.Container(title, padding=ft.Padding.only(
            left=side, right=side, top=top, bottom=6)))
    if body is not None:
        # A scrollable AlertDialog scrolls the whole panel, so nothing in it may
        # flex; otherwise the body gives way when the window is short.
        flex = {} if dlg.scrollable else dict(expand=True, expand_loose=True)
        parts.append(ft.Container(
            body, padding=ft.Padding.only(
                left=side, right=side, top=(6 if parts else top), bottom=6), **flex))
    if actions:
        parts.append(ft.Container(
            actions[0] if len(actions) == 1 else ft.Row(
                actions, spacing=10, tight=True, alignment=ft.MainAxisAlignment.END),
            alignment=ft.Alignment.CENTER_LEFT if dlg.rtl else ft.Alignment.CENTER_RIGHT,
            padding=ft.Padding.only(left=side, right=side, top=16, bottom=bottom)))
    else:
        parts.append(ft.Container(height=bottom - 6))
    width = _width_of(body)
    dlg.content = ft.Container(
        ft.Column(parts, spacing=0, tight=True),
        width=(width + 2 * side if width else None),
        border_radius=T.R_DLG, blur=ft.Blur(28, 28),
        gradient=ft.LinearGradient(begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT,
                                   colors=list(T.GRAD_DIALOG)),
        border=ft.Border.all(1, T.DIALOG_LINE))
    dlg.title, dlg.actions = None, []
    dlg.content_padding = ft.Padding.all(0)
    dlg.shape = ft.RoundedRectangleBorder(radius=T.R_DLG)
    dlg.bgcolor = dlg.surface_tint_color = ft.Colors.TRANSPARENT
    dlg.elevation = 0
    dlg.barrier_color = T.SCRIM
