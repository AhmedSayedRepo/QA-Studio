"""What Claude may start from a chat: run the tests, write test cases, save them,
file a bug. The open QA Studio window does the work, and only after the user
allowed it there (claude_chat_ui.py). Claude's own permission can be set to
"always", so it is not relied on.

mcp_server.py leaves the request in a file next to the saved settings and reads
how it goes from a second one, like the questions of claude_writer.py. Both are
per account. No Flet here: the server uses this module too."""
from __future__ import annotations

import os
import secrets
import threading
import time

import claude_writer as W

PICKUP = 8              # seconds until QA Studio must have seen a request
ENDED = ("done", "refused", "stopped", "failed")
NOT_OPEN = ("QA Studio didn't answer. Ask the user to open it on this PC and sign in. If it is open, it was updated "
            "meanwhile: close it and open it again.")


class NotDone(Exception):
    """A reason in words for Claude and the user."""


# ── Claude's end (mcp_server.py) ────────────────────────────────────────────

def _now():
    """What QA Studio works on or has just ended, {} when there is nothing."""
    path = W._path("work")
    job = W._read(path)
    try:
        silent = time.time() - os.path.getmtime(path)
    except OSError:
        return {}
    if job.get("state") in ENDED:
        return job if silent < W.OLD else {}
    if job and silent > W.SILENT:
        return dict(job, state="failed", message="QA Studio was closed before it finished.")
    return job


def _send(kind, data):
    """Leaves a request and waits until QA Studio took it."""
    path, id_ = W._path("request"), secrets.token_hex(8)
    W._write(path, {"id": id_, "kind": kind, "data": data, "at": time.time()})
    end = time.monotonic() + PICKUP
    while os.path.exists(path):
        if time.monotonic() > end:
            try:
                os.remove(path)
            except FileNotFoundError:
                break                       # taken at the last moment
            except OSError:
                pass
            raise NotDone(NOT_OPEN)
        time.sleep(.1)
    return id_


def start(kind, data):
    job = _now()
    if job and job["state"] not in ENDED:
        raise NotDone("QA Studio is still busy with %s. Call check_work for it, or stop_work to end it." % job["kind"])
    id_ = _send(kind, data)
    end = time.monotonic() + PICKUP
    while _now().get("id") != id_:
        if time.monotonic() > end:
            raise NotDone(NOT_OPEN)
        time.sleep(.1)
    return check()


def check():
    """How the work goes: waits a while for its end, so that Claude needn't ask often."""
    end, before = time.monotonic() + W.WAIT, None
    while True:
        job = _now()
        if not job:
            raise NotDone("QA Studio isn't working on anything that was started from a chat.")
        state = job["state"]
        if state in ENDED:
            return dict({"status": state, "work": job["kind"]}, **{k: job[k] for k in ("message", "result") if job.get(k)})
        out = {"status": "working", "work": job["kind"], "seconds": int(time.time() - job["since"]), "progress": job.get("progress") or ""}
        if state == "asking":
            out.update(status="waiting_for_the_user", message="A window in QA Studio on this PC asks the user to allow this. "
                       "Tell them to look there, then call check_work.")
        elif job.get("asks"):
            out["message"] = ("QA Studio's AI questions come to you, because the user chose Claude in its Settings. Call "
                              "explore_question and go on until it is done, then call check_work.")
            return out
        else:
            out["message"] = "Call check_work again."
        if out["seconds"] > W.LONG:
            out["message"] = ("This takes long. Stop asking now and tell the user. They can ask for the result later, and you "
                              "call check_work then.")
            return out
        if time.monotonic() >= end or before == "asking" and state != before:
            return out
        before = state
        time.sleep(.2)


def stop():
    job = _now()
    if not job or job["state"] in ENDED:
        raise NotDone("QA Studio isn't working on anything that was started from a chat.")
    _send("stop", {"id": job["id"]})
    return check()


# ── QA Studio's end (claude_chat_ui.py) ─────────────────────────────────────

def request():
    """The request that waits, or None. It is taken: nobody else gets it."""
    path = W._path("request")
    if not os.path.exists(path):
        return None
    asked = W._read(path)
    try:
        W._patiently(lambda: os.remove(path))
    except OSError:
        return None                         # Claude's end gave up on it
    fresh = isinstance(asked.get("at"), (int, float)) and abs(time.time() - asked["at"]) < 2 * PICKUP
    return asked if fresh and isinstance(asked.get("data"), dict) else None


def forget():
    """Nothing is left of an earlier sitting."""
    for kind in ("request", "work"):
        try:
            os.remove(W._path(kind))
        except OSError:
            pass


class Job:
    """One piece of work, from the request to its end."""

    def __init__(self, asked):
        self.id, self.kind, self.path = str(asked["id"]), str(asked["kind"]), W._path("work")
        self.lock, self.over, self.allowed = threading.Lock(), threading.Event(), False
        self.cancel = lambda: None          # what Stop does now
        self.data = {"id": self.id, "kind": self.kind, "state": "asking", "since": time.time()}
        W._write(self.path, self.data)
        threading.Thread(target=self._live, daemon=True).start()

    def _live(self):
        while not self.over.wait(W.BEAT):
            if self.path != W._path("work"):        # signed out
                self.cancel()
                self.end("stopped", "The user signed out of QA Studio.")
                break
            try:
                os.utime(self.path)
            except OSError:
                pass
        if not self.over.wait(0):
            return
        time.sleep(W.OLD)                           # the answer isn't kept for good
        if W._read(self.path).get("id") == self.id:
            try:
                os.remove(self.path)
            except OSError:
                pass

    def _put(self, **now):
        with self.lock:
            if self.over.is_set():
                return False
            self.data.update(now)
            if now.get("state") in ENDED:
                self.over.set()
            W._write(self.path, self.data)
            return True

    def working(self, progress="", **more):
        self._put(**dict({"state": "working", "progress": progress}, **more))

    def begin(self):
        """True once: the user allowed it, and nothing ended it before."""
        with self.lock:
            if self.allowed or self.over.is_set():
                return False
            self.allowed = True
            self.data.update(state="working", since=time.time(), progress="")
            W._write(self.path, self.data)
            return True

    def end(self, state, message="", result=None):
        return self._put(state=state, message=message, result=result)
