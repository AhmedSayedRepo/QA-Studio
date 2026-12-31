"""Explore the site without an AI key: the questions that site_explorer.py and
business_rules.py have for an AI go to Claude's desktop app instead, on the
user's own Claude plan.

QA Studio leaves a question in a file next to the saved settings. mcp_server.py,
which Claude's app started, gives it to Claude and leaves the answer in a second
file. Writer is QA Studio's end, question() and answer() are Claude's. What
comes back is treated like any AI answer: checked, shown and saved by the user.
Both files are per account, and are emptied as soon as they are used.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time

import store

WAIT = 25               # seconds one tool call may wait: Claude's app gives up after 60
BEAT = 2
SILENT = 20             # seconds without a sign of life: QA Studio was closed
OLD = 600               # seconds the end of an exploration is told
MAX_ANSWER = 200_000

_LIST = re.compile(r'JSON object only:\s*\{"(\w+)": \[')        # the list that the question asks for


class NotWaiting(Exception):
    """A reason in words for Claude and the user."""


def _path(kind):
    return "%s.claude-%s.json" % (os.path.splitext(store.CRED_FILE)[0], kind)


def _patiently(do):
    """Windows refuses a file for the moment that the other side has it open."""
    for _ in range(40):
        try:
            return do()
        except PermissionError:
            time.sleep(.05)
    return do()


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = "%s.%s" % (path, secrets.token_hex(4))        # both ends may write the answer file at once
    with open(new, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    _patiently(lambda: os.replace(new, path))


def _read(path):
    def load():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    try:
        data = _patiently(load)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# ── QA Studio's end ─────────────────────────────────────────────────────────

class Writer:
    def __init__(self, stopped, on_ask=None, on_seen=None):
        """on_ask: a question is there. on_seen: Claude has read it."""
        self.stopped, self.on_ask, self.on_seen = stopped, on_ask or (lambda: None), on_seen or (lambda: None)
        self.question, self.reply = _path("question"), _path("answer")     # of the account that started it
        self.over = threading.Event()
        _write(self.reply, {})
        _write(self.question, {"state": "busy"})
        threading.Thread(target=self._live, daemon=True).start()

    def _live(self):
        while not self.over.wait(BEAT):
            try:
                os.utime(self.question)
            except OSError:
                pass

    def ask(self, prompt):
        """Claude's answer as text, or "{}" when the user stops."""
        id_, wanted, seen = secrets.token_hex(4), _LIST.search(prompt), False
        _write(self.question, {"state": "ask", "id": id_, "prompt": prompt, "list": wanted[1] if wanted else ""})
        self.on_ask()
        try:
            while not self.stopped():
                got = _read(self.reply)
                if got.get("id") == id_:
                    if not seen:
                        seen = True
                        self.on_seen()
                    if "value" in got:
                        return json.dumps(got["value"], ensure_ascii=False)
                time.sleep(.3)
            return "{}"
        finally:
            _write(self.question, {"state": "busy"})
            _write(self.reply, {})

    def finish(self, message):
        """The end, in words for Claude to pass on."""
        self.over.set()
        _write(self.reply, {})
        _write(self.question, {"state": "done", "message": message})


# ── Claude's end (mcp_server.py) ────────────────────────────────────────────

def _now():
    path = _path("question")
    q = _read(path)
    try:
        silent = time.time() - os.path.getmtime(path)
    except OSError:
        silent = 0
    if q.get("state") not in ("ask", "busy", "done") or silent > (OLD if q["state"] == "done" else SILENT):
        raise NotWaiting("QA Studio isn't waiting for test cases. In QA Studio, open Automation > Source > Explore the site, "
                         "fill in the site, and choose the button that uses Claude. Then call explore_question again.")
    return q


def question():
    """The question that waits, what is going on instead, or how it ended."""
    end = time.monotonic() + WAIT
    while True:
        q = _now()
        if q["state"] == "done":
            return {"status": "done", "message": q.get("message") or ""}
        if q["state"] == "ask":
            got = _read(_path("answer"))
            if got.get("id") != q["id"]:
                _write(_path("answer"), {"id": q["id"]})
            if got.get("id") != q["id"] or "value" not in got:
                return {"status": "question", "question_id": q["id"], "question": q["prompt"],
                        "next": "Pass the JSON object as `answer` to explore_answer, not in the chat."}
        if time.monotonic() >= end:
            return {"status": "working", "message": "QA Studio is still opening the site's pages. Call explore_question again."}
        time.sleep(.3)


def answer(question_id, value):
    q = _now()
    if q["state"] != "ask" or q["id"] != question_id or "value" in _read(_path("answer")):
        raise NotWaiting("That question isn't waiting anymore. Call explore_question for the current one.")
    if isinstance(value, str):
        from site_explorer import _answer_object
        value = _answer_object(value)
    if q["list"] and not isinstance(value.get(q["list"]), list):
        raise NotWaiting('`answer` must be the JSON object that the question describes, with the list "%s". '
                         "Send it again with the same question_id." % q["list"])
    _write(_path("answer"), {"id": question_id, "value": value})
    return question()
