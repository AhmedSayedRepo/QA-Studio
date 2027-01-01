"""The Automation run without an AI key: Generate, and writing the test cases of
a story. While such a run works, engine.ai_complete hands the run's questions to
Claude's desktop app (claude_writer.py). Questions of other screens still use
the key, and so does every run that wasn't started with a Claude button."""
from __future__ import annotations

import claude_writer
import strings

TAGS = frozenset(claude_writer.NEEDS)
_ENDS = {
    "generated": "The test scripts are ready in QA Studio.",
    "generated_file": "The test scripts are ready in QA Studio.",
    "nothing": "Nothing new had to be generated: the existing tests were kept.",
    "blocked": "QA Studio stopped before writing scripts, because some steps have no verified element on the site. Its "
               "Activity log lists them.",
    "stopped": "The user stopped the run.",
    "failed": "The run failed.",
}


class Route:
    """What engine.AI_ROUTE needs: tags, together and ask()."""
    tags, together = TAGS, claude_writer.TOGETHER

    def __init__(self, app):
        self.app, self.seen = app, False
        self.writer = claude_writer.Writer(
            lambda: app._auto_stop, on_seen=self._on_seen, on_idle=self._on_idle,
            hide={app.auto_login_pass: "TEST_PASSWORD", app.auto_login_user: "TEST_USER"})

    def ask(self, prompt, tag):
        import engine as E
        reply = self.writer.ask(prompt, tag)
        if self.app._auto_stop or self.writer.over.is_set():
            raise E.StopRequested()
        return reply

    def _on_seen(self):
        if not self.seen:
            self.seen = True
            self.app._auto_logmsg(strings.t("cg_seen"), "ok")

    def _on_idle(self, idle):
        if idle:
            self.app._auto_logmsg(strings.t("cg_wait"), "warn")
        _paint(self.app)


def waiting(app):
    """The run has a question and nobody in Claude reads it."""
    route = getattr(app, "_claude_route", None)
    return bool(route and route.writer.idle)


def start(app):
    """Before the run's thread. Raises claude_writer.Busy or OSError."""
    import engine as E
    app._claude_route = E.AI_ROUTE = Route(app)


def begin(app):
    """start(), or the reason on the screen and False."""
    app._auto_stop = False              # of the run before
    try:
        start(app)
        return True
    except claude_writer.Busy:
        app._toast(strings.t("cg_busy"))
    except OSError as exc:
        app._toast(str(exc)[:200])
    return False


def finish(app, message=""):
    import engine as E
    route = getattr(app, "_claude_route", None)
    if not route:
        return
    app._claude_route = E.AI_ROUTE = None
    if not message:
        kind, detail = getattr(app, "_auto_result", None) or ("", "")
        message = _ENDS.get(kind, "QA Studio is done. The user sees the result there.")
        if kind == "failed" and detail:
            message += " " + str(detail)
    try:
        route.writer.finish(message)
    except OSError:
        pass
    _paint(app)


def around(app, work):
    """work(), and then the end for Claude, whatever happens."""
    def run():
        try:
            work()
        finally:
            finish(app)
    return run


def _paint(app):
    def paint():
        import automation
        automation.paint_banner(app)
    if getattr(app, "active", None) == "automation":
        app.ui_safe(paint)
