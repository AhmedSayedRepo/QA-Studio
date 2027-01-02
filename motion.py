"""motion.py — QA Studio's short UI animations.

Screen entrance, row reveals, count-ups, ring/bar tweens and the hover lift.
Kept quick on purpose: slow or staggered motion reads as loading.

Every helper is fail-soft and ends on the real value: if a control has already
been replaced by a newer render, or a Flet build lacks a property, the screen
simply shows its final state without the animation.
"""
import contextlib
import itertools
import threading
import time

import flet as ft
import theme as T

ENTER_MS = 220      # screen body after navigation
ROW_MS = 180        # a new log line / an opened group's rows
OUT_MS = 120        # rows leaving when a group closes
COUNT_MS = 650      # report numbers and rings
BAR_MS = 280        # run progress bar and story rings
HOVER_MS = 130
MAX_REVEAL = 40     # more rows than this at once appear without animation

_FPS = 24
_screens = itertools.count(1)


def anim(ms):
    try:
        return ft.Animation(ms, ft.AnimationCurve.EASE_OUT)
    except Exception:
        return ms


def ease_out(k):
    return 1 - (1 - k) ** 3


def start(app, fn):
    """Run fn off the UI thread (Flet's runner when there is one, so the
    updates paint without waiting for the window to be focused again)."""
    try:
        runner = getattr(getattr(app, "page", None), "run_thread", None)
        if callable(runner):
            runner(fn)
            return
        threading.Thread(target=fn, daemon=True).start()
    except Exception:
        pass


def locked(app):
    """The app's render lock (re-entrant). Flet 0.85 corrupts the window's
    control tree when two threads change and update controls at once, so every
    change + update() made off the UI event loop happens inside this."""
    return getattr(app, "_render_lock", None) or contextlib.nullcontext()


def wake(app):
    """Send now. Flet 0.85 queues an update made on a worker thread without
    waking its event loop, so it can sit unsent until something else does
    (a mouse move, a focus change)."""
    try:
        app.page.session.connection.loop.call_soon_threadsafe(lambda: None)
    except Exception:
        pass


def update(app, *controls):
    """control.update() for each, serialized with full renders."""
    with locked(app):
        for c in controls:
            try:
                c.update()
            except Exception:
                pass    # no longer on the page: the newer render already shows it
    wake(app)


def after_mount(app, fn):
    """Queue fn until the screen being built is actually on the page."""
    queue = getattr(app, "_fx_queue", None)
    if queue is None:
        queue = app._fx_queue = []
    queue.append(fn)


def run_mounted(app):
    queue, app._fx_queue = getattr(app, "_fx_queue", None) or [], []
    for fn in queue:
        start(app, fn)


# ── screen entrance ──────────────────────────────────────────────────────────
def screen_wrapper(content, hidden):
    """The stable holder around a screen's body. `hidden` = it will fade + rise
    in once mounted (reveal_screen)."""
    w = ft.Container(content, expand=True)
    try:
        if hidden:
            # A new key, so the window builds a new widget that starts hidden
            # (otherwise it reuses the old screen's and fades that one out).
            w.key = f"screen-{next(_screens)}"
        w.animate_opacity = anim(ENTER_MS)
        w.animate_offset = anim(ENTER_MS)
        w.opacity = 0.0 if hidden else 1.0
        w.offset = ft.Offset(0, 0.012 if hidden else 0)
    except Exception:
        hidden = False
    w._qa_hidden = hidden
    return w


def reveal_screen(app, wrapper):
    if wrapper is None or getattr(wrapper, "_qa_hidden", False) is not True:
        return

    def go():
        time.sleep(0.03)
        with locked(app):
            wrapper._qa_hidden = False
            wrapper.opacity = 1.0
            wrapper.offset = ft.Offset(0, 0)
            update(app, wrapper)
    start(app, go)


# ── rows fading in / out ─────────────────────────────────────────────────────
def prepare(controls, dy=0.35):
    """Call before the controls are mounted (or shown); follow with reveal()."""
    for c in controls:
        try:
            c.animate_opacity = anim(ROW_MS)
            c.animate_offset = anim(ROW_MS)
            c.opacity = 0.0
            c.offset = ft.Offset(0, dy)
        except Exception:
            pass


def reveal(app, parent, controls):
    """Animate prepare()d controls in, after the update that put them on the page."""
    controls = list(controls)
    if not controls:
        return

    def go():
        time.sleep(0.03)
        with locked(app):
            for c in controls:
                try:
                    c.opacity = 1.0
                    c.offset = ft.Offset(0, 0)
                except Exception:
                    pass
            update(app, parent)
    start(app, go)


def fade_out(app, parent, controls):
    """Fade rows out and wait for it. Blocks: call from a worker thread. The
    caller removes/hides the rows, then restores them with restore()."""
    controls = list(controls)
    if not controls or len(controls) > MAX_REVEAL:
        return
    with locked(app):
        for c in controls:
            try:
                c.animate_opacity = anim(OUT_MS)
                c.opacity = 0.0
            except Exception:
                pass
        update(app, parent)
    time.sleep(OUT_MS / 1000)


def restore(controls):
    for c in controls:
        try:
            c.opacity = 1.0
        except Exception:
            pass


# ── tweens ───────────────────────────────────────────────────────────────────
def _frames(app, ms, apply):
    """apply(k) with k running 0→1 (eased); always finishes with apply(1)."""
    n = max(1, int(ms / 1000 * _FPS))
    try:
        for i in range(1, n):
            time.sleep(ms / 1000 / n)
            with locked(app):
                if apply(ease_out(i / n)) is False:
                    return
        time.sleep(ms / 1000 / n)
    finally:
        with locked(app):
            apply(1.0)


def set_ring(ring, pct):
    """ring = ui.progress_ring(...)."""
    try:
        ring._qa_ring.value = pct / 100
        ring._qa_label.value = f"{int(round(pct))}%"
    except Exception:
        pass


def count_up(app, numbers=(), rings=(), ms=COUNT_MS):
    """numbers = [(Text, int)], rings = [(progress_ring, from_pct, to_pct)].
    Sets the starting values now; runs once the screen is mounted."""
    numbers = [(t, n) for t, n in numbers if isinstance(n, int) and n > 0]
    rings = [(r, a, b) for r, a, b in rings if b > a]
    if not numbers and not rings:
        return
    for text, _n in numbers:
        text.value = "0"
    for ring, a, _b in rings:
        set_ring(ring, a)

    def apply(k):
        for text, n in numbers:
            text.value = str(int(round(n * k)))
        for ring, a, b in rings:
            set_ring(ring, a + (b - a) * k)
        update(app, *[t for t, _n in numbers], *[r for r, _a, _b in rings])

    after_mount(app, lambda: _frames(app, ms, apply))


def smooth_value(app, bar, target, ms=BAR_MS):
    """Move a ProgressBar forward smoothly. Backwards, unknown (None) and first
    values are set directly, for the caller's own update to send."""
    cur = getattr(bar, "value", None)
    token = object()
    bar._qa_tween = token
    if (not isinstance(cur, (int, float)) or not isinstance(target, (int, float))
            or target <= cur):
        bar.value = target
        return

    def apply(k):
        if getattr(bar, "_qa_tween", None) is not token:
            return False          # a newer value took over
        bar.value = cur + (target - cur) * k
        update(app, bar)

    start(app, lambda: _frames(app, ms, apply))


# ── hover ────────────────────────────────────────────────────────────────────
def hover_lift(card, expand=False, rise=0.05):
    """Wrap a card so it rises (by this part of its height) and gains a shadow
    under the mouse. The hover area is the still outer box, so the edge does not
    flicker as it moves."""
    try:
        card.offset = ft.Offset(0, 0)
        card.animate_offset = anim(HOVER_MS)
        card.animate = anim(HOVER_MS)
        rest_border, rest_shadow = card.border, card.shadow
        line = getattr(getattr(rest_border, "top", None), "width", None) or 1

        def _hover(e, _c=card):
            on = e.data in (True, "true", "True")
            try:
                _c.offset = ft.Offset(0, -rise if on else 0)
                _c.border = ft.Border.all(line, ft.Colors.with_opacity(0.5, T.VIOLET)) if on else rest_border
                _c.shadow = (ft.BoxShadow(blur_radius=22, blur_style=ft.BlurStyle.OUTER,
                                          color=ft.Colors.with_opacity(0.24, T.VIOLET_INK))
                             if on else rest_shadow)
                _c.update()
            except Exception:
                pass
        return ft.Container(card, expand=expand or None, on_hover=_hover)
    except Exception:
        return card
