"""QA Studio without an AI key: the questions that it has for an AI go to Claude's
desktop app instead, on the user's own Claude plan (claude_run.py decides when).

QA Studio leaves a question in a file next to the saved settings. mcp_server.py,
which Claude's app started, gives it to Claude and leaves the answer in a second
file. Writer is QA Studio's end, question() and answer() are Claude's. What
comes back is treated like any AI answer, with the same checks.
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
OLD = 600               # seconds the end is told
LONG = 600              # seconds without a question: Claude need not go on asking
UNREAD = 3              # seconds a question may wait before the user is asked to send the message
UNANSWERED = 240        # the same once it was read: the plan's limit was reached, or the chat was closed
MAX_ANSWER = 200_000
GATHER = .6             # seconds to wait for questions that can go along
TOGETHER = 5            # questions of one kind in one go: each trip costs the user's plan
MAX_TOGETHER = 60_000   # characters
MAX_IMAGES = 900_000    # characters of pictures with one question: Claude's app takes 1 MB

# What the answer to a question must hold, by its usage tag in engine.py. The server takes
# objects only, so a list or plain text comes back under a name of our own.
NEEDS = {"evaluate_existing_steps": "adequate", "dedupe_titles_ai": "duplicate_numbers",
         "sprint_plan_complexity": "list", "translation": "list", "perf_explain": "summary",
         "automation_compile": "intents", "automation_match_element": "idx", "automation_tiebreak": "idx",
         "propose_steps": "steps", "failure_triage": "verdict", "dedupe_ai_clusters": "groups",
         "generate_titles": "titles", "generate_steps": "steps"}

_WRAPPED = {"list": '\n\nPass the JSON array as `answer` like this: {"list": [...]}',
            "text": '\n\nPass your whole answer as `answer` like this: {"text": "..."}'}
_ONE = ("idx", "verdict", "adequate", "summary", "text")       # not a list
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

class _Question:
    def __init__(self, prompt, kind, images, stopped, on_seen, hide):
        found = _LIST.search(prompt)
        self.need = NEEDS.get(kind) or (found[1] if found else "text")
        self.hidden = {}
        for secret, name in sorted((hide or {}).items(), key=lambda x: -len(x[0] or "")):
            for text in {secret, json.dumps(secret)[1:-1], json.dumps(secret, ensure_ascii=False)[1:-1]} if secret else ():
                prompt, n = re.subn(r"(?<!\w)%s(?!\w)" % re.escape(text), lambda m: "{%s}" % name, prompt)
                if n:
                    self.hidden["{%s}" % name] = secret
        self.prompt, self.kind, self.stopped, self.on_seen = prompt + _WRAPPED.get(self.need, ""), kind, stopped, on_seen
        self.reply, self.images, room = None, [], MAX_IMAGES
        for image in images or ():
            if len(image["data"]) < room:
                room -= len(image["data"])
                self.images.append(image)

    def take(self, value):
        """Claude's answer, as the text that an AI provider would have sent."""
        value = self._unmasked(value)
        self.reply = value["text"] if self.need == "text" else json.dumps(value["list"] if self.need == "list" else value, ensure_ascii=False)

    def _unmasked(self, value):
        if isinstance(value, str):
            for name, secret in self.hidden.items():
                value = value.replace(name, secret)
            return value
        if isinstance(value, dict):
            return {k: self._unmasked(v) for k, v in value.items()}
        return [self._unmasked(v) for v in value] if isinstance(value, list) else value


def _together(questions):
    """Several questions as one, with what they all share said once."""
    texts = [q.prompt for q in questions]
    start = os.path.commonprefix(texts)
    start = start[:start.rfind("\n") + 1]
    rest = [t[len(start):] for t in texts]
    end = os.path.commonprefix([t[::-1] for t in rest])[::-1]
    end = end[end.find("\n"):] if "\n" in end else ""
    parts = ["Here are %d separate questions. Answer each one on its own, as if it were the only one. Pass one JSON object "
             'as `answer`, with the answer to question 1 under "1", and so on: {"1": {...}, "2": {...}}' % len(texts)]
    if start.strip():
        parts.append("=== Every question begins with this ===\n" + start)
    parts += ["=== Question %d ===\n%s" % (n, t[:len(t) - len(end)]) for n, t in enumerate(rest, 1)]
    if end.strip():
        parts.append("=== Every question ends with this ===" + end)
    return "\n\n".join(parts)


class Writer:
    """One talk with Claude: any number of questions, and then the end."""

    def __init__(self, on_idle=None, unread=None):
        """on_idle(True): nobody reads or answers the question, on_idle(False): that is over."""
        self.unread = unread or UNREAD
        self.on_idle, self.idle, self.kind = on_idle or (lambda idle: None), False, ""
        self.question, self.reply = _path("question"), _path("answer")     # of the account that started it
        self.over, self.turn, self.lock, self.waiting = threading.Event(), threading.Lock(), threading.Lock(), []
        _write(self.reply, {})
        self._rest()
        threading.Thread(target=self._live, daemon=True).start()

    def _live(self):
        while not self.over.wait(BEAT):
            try:
                os.utime(self.question)
            except OSError:
                pass

    def _put(self, data, reply=False):
        """Writes the question, unless the end was told meanwhile."""
        with self.lock:
            if not self.over.is_set():
                _write(self.question, data)
                if reply:
                    _write(self.reply, {})

    def _rest(self, reply=False):
        self._put({"state": "busy", "since": time.time()}, reply)

    def _ended(self, questions):
        return self.over.is_set() or all(q.stopped() for q in questions)

    def _set_idle(self, idle):
        if idle != self.idle:
            self.idle = idle
            self.on_idle(idle)

    def ask(self, prompt, kind="", images=(), stopped=None, on_seen=None, hide=None):
        """Claude's answer as text, or None when stopped() or the talk is over.
        Questions of one kind that other threads ask meanwhile go along in the
        same trip. on_seen: Claude has read it. hide: {text that Claude must not
        get: the name it sees instead}, put back in the answer."""
        mine = _Question(prompt, kind, images, stopped or (lambda: False), on_seen or (lambda: None), hide)
        with self.lock:
            self.waiting.append(mine)
        try:
            while mine.reply is None and not self._ended([mine]):
                if self.turn.acquire(timeout=.3):
                    try:
                        if mine.reply is None and not self._ended([mine]):
                            self._send(self._group(mine))
                    finally:
                        self.turn.release()
            return mine.reply
        finally:
            with self.lock:
                if mine in self.waiting:
                    self.waiting.remove(mine)

    def _group(self, mine):
        """mine and what can go along, once no more of them arrive."""
        def same():
            with self.lock:
                return [q for q in self.waiting if q.kind == mine.kind and q is not mine and not q.images]
        if not mine.kind or mine.images:
            return [mine]
        others = []
        while len(others) < TOGETHER - 1 and not self._ended([mine]):
            time.sleep(GATHER)
            if len(same()) == len(others):
                break
            others = same()
        group, size = [mine], len(mine.prompt)
        for q in others:
            size += len(q.prompt)
            if len(group) == TOGETHER or size > MAX_TOGETHER:
                break
            group.append(q)
        return group

    def _send(self, group):
        id_, seen, since = secrets.token_hex(4), False, time.monotonic()
        self.kind = group[0].kind
        self._put({"state": "ask", "id": id_, "needs": [q.need for q in group], "images": group[0].images,
                   "prompt": group[0].prompt if len(group) == 1 else _together(group)})
        try:
            while not self._ended(group):
                got = _read(self.reply)
                if got.get("id") == id_:
                    if not seen:
                        seen, since = True, time.monotonic()
                        self._set_idle(False)
                        for q in group:
                            q.on_seen()
                    if "value" in got:
                        for n, q in enumerate(group, 1):
                            q.take(got["value"] if len(group) == 1 else got["value"][str(n)])
                        return
                if time.monotonic() - since > (UNANSWERED if seen else self.unread):
                    self._set_idle(True)
                time.sleep(.3)
        finally:
            self._set_idle(False)
            self._rest(reply=True)

    def finish(self, message):
        """The end, in words for Claude to pass on."""
        with self.lock:
            if self.over.is_set():
                return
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
        raise NotWaiting("QA Studio isn't waiting for Claude. In QA Studio, choose Claude in Settings > Connect to Claude, then "
                         "start what you want there. Call explore_question again after that.")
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
                return {"status": "question", "question_id": q["id"], "question": q["prompt"], "images": q.get("images") or [],
                        "next": "Pass the JSON object as `answer` to explore_answer, not in the chat."}
        elif time.time() - q.get("since", 0) > LONG:
            return {"status": "later", "message": "QA Studio is still working and has had no question for a while. Stop here. Tell "
                    "the user that QA Studio shows the message to send again when it needs Claude."}
        if time.monotonic() >= end:
            return {"status": "working", "message": "QA Studio is still working. Call explore_question again."}
        time.sleep(.3)


def _fits(value, need):
    if not isinstance(value, dict) or need not in value:
        return False
    return isinstance(value[need], str) if need == "text" else need in _ONE or isinstance(value[need], list)


def _object(text, needs):
    """An answer that came as text. One list or plain text may come without its name."""
    import engine as E
    try:
        data = E.parse_json_robust(text)
    except Exception:       # noqa: BLE001 - not JSON
        data = None
    if isinstance(data, dict):
        return data
    if needs == ["text"]:
        return {"text": text}
    return {needs[0]: data} if len(needs) == 1 and isinstance(data, list) else {}


def answer(question_id, value):
    q = _now()
    if q["state"] != "ask" or q["id"] != question_id or "value" in _read(_path("answer")):
        raise NotWaiting("That question isn't waiting anymore. Call explore_question for the current one.")
    needs = q["needs"]
    if isinstance(value, str):
        value = _object(value, needs)
    if len(needs) == 1:
        if not _fits(value, needs[0]):
            raise NotWaiting('`answer` must be the JSON object that the question describes, with "%s". '
                             "Send it again with the same question_id." % needs[0])
    else:
        bad = [str(n) for n, need in enumerate(needs, 1) if not _fits(value.get(str(n)), need)]
        if bad:
            raise NotWaiting('`answer` must hold the answers to all %d questions, under "1" to "%d", each with "%s". Missing or '
                             'not as asked: %s. Send all of them again with the same question_id.'
                             % (len(needs), len(needs), needs[0], ", ".join('"%s"' % n for n in bad)))
    _write(_path("answer"), {"id": question_id, "value": value})
    return question()
