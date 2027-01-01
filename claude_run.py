"""Claude instead of an API key, as one choice in Settings (creds["ai_source"]).

Every question for an AI goes through engine.ai_complete. While Claude is chosen
it hands them to Route, which passes them to Claude's desktop app over the files
of claude_writer.py. A run (Run, Automation, Explore the site) keeps one talk open
from its start to its end. Any other question opens one by itself."""
from __future__ import annotations

import contextlib
import threading
import time

import claude_link
import claude_writer
import sign_in_code
import strings

FROM_CHAT = 60          # seconds before the message to send shows, when a chat started the run and knows already
LINGER = 30             # seconds the talk stays open after a question outside a run: another may follow
_APART = ("sprint_plan_complexity", "translation", "perf_explain", "site_explore")      # not ended by Stop in Automation
_ENDS = {
    "generated": "The test scripts are ready in QA Studio.",
    "generated_file": "The test scripts are ready in QA Studio.",
    "partly": "The test scripts are ready in QA Studio, without the cases that have a step with no verified element on the site. "
              "Its Activity log names them.",
    "nothing": "Nothing new had to be generated: the existing tests were kept.",
    "blocked": "QA Studio stopped before writing scripts, because some steps have no verified element on the site. Its "
               "Activity log lists them.",
    "stopped": "The user stopped the run.",
    "failed": "The run failed.",
}


def on(app):
    """Claude is chosen, and this kind of app can reach it: not the phone or the single-file build."""
    return app.creds.get("ai_source") == "claude" and claude_link.available()


class Route:
    """What engine.AI_ROUTE needs: on(), together and ask()."""
    together = claude_writer.TOGETHER

    def __init__(self, app):
        self.app, self.lock = app, threading.RLock()
        self.writer, self.box = None, None
        self.runs = self.asking = self.held = 0
        self.last, self.skipped = 0.0, float("-inf")

    def on(self):
        return on(self.app)

    def ask(self, prompt, tag="", images=(), stopped=None, on_seen=None):
        import engine as E
        app, stopped = self.app, stopped or self._stop_of(tag)
        with self.lock:
            if not self.runs and time.monotonic() - self.skipped < 5:        # the next part of what the user skipped
                raise RuntimeError(strings.t("cg_skipped"))
            self.asking += 1
        try:
            with self.lock:
                writer = self._open()
            reply = writer.ask(prompt, tag or "", images, stopped, on_seen or self._on_seen,
                               {**{secret: "TEST_SECRET" for secret in sign_in_code.typed(app)},
                                app.auto_login_pass: "TEST_PASSWORD", app.auto_login_user: "TEST_USER"})
        finally:
            with self.lock:
                self.asking -= 1
                self._rest()
        if reply is None:
            raise E.StopRequested() if stopped() else RuntimeError(strings.t("cg_skipped"))
        return reply

    def _stop_of(self, tag):
        """Stop ends the wait for an answer: of the run that asks, not one pressed before."""
        import engine as E
        app, gone, apart = self.app, E.asking_gone(), E.stop_is_own() or E._STOP_EVENT.is_set()
        return lambda: bool(gone and gone.is_set() or not apart and E._STOP_EVENT.is_set()
                            or app._auto_running and app._auto_stop and tag not in _APART)

    def _open(self, unread=None):
        if not self.writer:
            self.writer = claude_writer.Writer(self._on_idle, **({"unread": unread} if unread else {}))
        return self.writer

    def begin(self, chat=False):
        with self.lock:
            self.runs += 1
            try:
                if chat:
                    self.close()            # an earlier talk would show the message at once
                self._open(FROM_CHAT if chat else None)
            except OSError:
                pass                    # said by the first question, which tries again

    def finish(self, message):
        with self.lock:
            self.runs -= 1
            if not self.runs and not self.asking:
                self.close(message)

    def hold(self):
        """Work began whose question for Claude comes later: until release(),
        Claude hears that QA Studio is still working, not that it is done."""
        with self.lock:
            self.held += 1
            try:
                self._open()
            except OSError:
                pass                    # said by the question itself

    def release(self):
        with self.lock:
            self.held -= 1
            self._rest()

    def _rest(self):
        if self.writer and not self.runs and not self.asking and not self.held:
            self.last = time.monotonic()
            timer = threading.Timer(LINGER, self._close_when_quiet)
            timer.daemon = True
            timer.start()

    def _close_when_quiet(self):
        with self.lock:
            if not self.runs and not self.asking and not self.held and time.monotonic() - self.last >= LINGER - .1:
                self.close()

    def close(self, message="QA Studio has what it needed. The user sees the result there."):
        with self.lock:
            writer, self.writer = self.writer, None
        if writer:
            try:
                writer.finish(message)
            except OSError:
                pass

    def skip(self, e=None):
        """The user doesn't want to wait: what asked goes on as if the AI had failed."""
        self.skipped = time.monotonic()
        self.close("The user chose to go on without an answer.")

    def _on_seen(self):
        if self.app._auto_running:
            self.app._auto_logmsg(strings.t("cg_seen"), "ok")

    def _on_idle(self, idle):
        if idle and self.app._auto_running:
            self.app._auto_logmsg(strings.t("cg_wait"), "warn")
        paint(self.app)


def install(app):
    import engine as E
    app._claude_route = E.AI_ROUTE = Route(app)
    return app._claude_route


def begin(app, chat=False):
    """Before a run. True when it uses Claude: then finish() must follow."""
    if not on(app):
        return False
    app._claude_route.begin(chat)
    return True


def finish(app, message=""):
    if not message:
        kind, detail = getattr(app, "_auto_result", None) or ("", "")
        message = _ENDS.get(kind, "QA Studio is done. The user sees the result there.")
        if kind == "failed" and detail:
            message += " " + str(detail)
    app._claude_route.finish(message)


@contextlib.contextmanager
def later(app):
    """Work that asks the AI only at its end, such as a Performance run."""
    route = getattr(app, "_claude_route", None)
    if not (route and route.on()):
        yield
        return
    route.hold()
    try:
        yield
    finally:
        route.release()


def around(app, work, ending=lambda: "", chat=False):
    """work(), and then the end for Claude, whatever happens. chat: a chat with Claude started it."""
    def run():
        begun = begin(app, chat)
        try:
            work()
        finally:
            if begun:
                finish(app, ending())
    return run


def paint(app):
    """The message to send in Claude's app, over whatever screen is open."""
    def draw():
        import site_explorer_ui as U
        route = app._claude_route
        with route.lock:
            writer, page = route.writer, app.page
            explorer = app.__dict__.get("_site_explorer")
            show = bool(writer and writer.idle) and not (writer.kind == "site_explore" and explorer and explorer.visible)
            if route.box in page.overlay:
                page.overlay.remove(route.box)
            route.box = U.claude_box(app, None if route.runs else route.skip) if show else None
            if show:
                page.overlay.append(route.box)
        page.update()
    app.ui_safe(draw)
