"""Results of one automated run, read back from the project QA Studio generated.

Every generated project (Playwright, Cypress, Selenium) writes the same file
after each run, next to its HTML report: qa-studio-run.json, schema 1. This
module is the only reader. The file sits in a project folder that other people
and tools can edit, so nothing in it is trusted: wrong types become defaults,
secrets are masked, and a screenshot or video path is kept only when it is a
real file inside the project.
"""
from __future__ import annotations

import json
import ntpath
import os
import re
import time

from failure_analysis.privacy import sanitize_text

SCHEMA_VERSION = 1
MAX_BYTES = 32 * 1024 * 1024
MAX_TESTS = 20000
MAX_STEPS = 500
MAX_PAGE = 40           # lines of the page outline
MAX_FIELD = 10000       # the generated projects cap an error at about 4000 characters
MAX_SECONDS = 10        # masking a real run takes well under a second
OMITTED = "[text omitted: size limit]"

RESULT_FILES = {
    "playwright": "playwright-report/qa-studio-run.json",
    "cypress": "cypress/reports/qa-studio-run.json",
    "selenium": "target/qa-studio-run.json",
}
_SECRET_KEY = re.compile(r"PASS|PWD|SECRET|TOKEN|KEY", re.I)
STATUSES = ("passed", "failed", "skipped", "flaky")


def load(project_dir, target, since=None, secrets=()):
    """The last run's results, or None when there are none that can be used.

    `since` (epoch seconds) ignores a file left by an earlier run."""
    path = os.path.join(project_dir, *RESULT_FILES[target].split("/"))
    try:
        if since is not None and os.path.getmtime(path) < since:
            return None
        with open(path, "rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION \
            or not isinstance(data.get("tests"), list):
        return None

    deadline = time.monotonic() + MAX_SECONDS

    def text(value):
        if not isinstance(value, str) or not value:
            return ""
        # Left out whole, never cut: a cut could keep the start of a secret.
        if len(value) > MAX_FIELD or time.monotonic() > deadline:
            return OMITTED
        return sanitize_text(value, tuple(secrets))

    totals, env = data.get("totals"), data.get("env")
    totals = totals if isinstance(totals, dict) else {}
    env = env if isinstance(env, dict) else {}
    return {
        "schema_version": SCHEMA_VERSION,
        "tool_version": text(data.get("tool_version")),
        "framework": text(data.get("framework")),
        "started_at": text(data.get("started_at")),
        "duration_ms": _count(data.get("duration_ms")),
        "setup_error": text(data.get("setup_error")),
        "totals": {k: _count(totals.get(k)) for k in ("total",) + STATUSES},
        "env": {text(k): text(v) for k, v in list(env.items())[:32]},
        "tests": [_test(t, project_dir, text) for t in data["tests"][:MAX_TESTS] if isinstance(t, dict)],
    }


def project_secrets(project_dir):
    """Passwords and keys this project's tests can type or send (its .env and the
    environment), for `secrets`. Under 4 characters a value would mask plain words."""
    pairs = [(k, v) for k, v in os.environ.items()]
    try:
        with open(os.path.join(project_dir, ".env"), encoding="utf-8-sig", errors="replace") as f:
            for line in f.read(1024 * 1024).splitlines():
                key, eq, value = line.partition("=")
                if eq and not key.lstrip().startswith("#"):
                    pairs.append((key.strip(), value.strip().strip("\"'")))
    except OSError:
        pass
    return tuple(sorted({v for k, v in pairs if len(v) >= 4 and _SECRET_KEY.search(k)}))


def failures(run):
    """The tests that failed (a flaky test passed on its retry, so it is not one)."""
    return [t for t in (run or {}).get("tests", []) if t["status"] == "failed"]


def _test(raw, project_dir, text):
    steps = raw.get("steps")
    steps = [text(s) for s in steps[:MAX_STEPS]] if isinstance(steps, list) else []
    page = raw.get("page")          # buttons, headings and messages shown when it failed
    at = raw.get("failed_step")
    out = {k: text(raw.get(k)) for k in ("story", "browser", "file", "title", "data_set",
                                         "error_type", "error", "stack", "site_down")}
    out.update(
        status=raw.get("status") if raw.get("status") in STATUSES else "unknown",
        duration_ms=_count(raw.get("duration_ms")),
        steps=steps,
        page=[text(s) for s in page[:MAX_PAGE]] if isinstance(page, list) else [],
        failed_step=at if type(at) is int and 0 <= at < len(steps) else None,
        screenshot=_artifact(project_dir, raw.get("screenshot")),
        video=_artifact(project_dir, raw.get("video")),
    )
    return out


def _count(value):
    return value if type(value) is int and value >= 0 else 0


def _artifact(project_dir, value):
    """The path, relative to the project, when it is a file inside the project."""
    if not isinstance(value, str) or not value:
        return ""
    # Refused by its spelling, before any file is touched: on Windows, merely
    # resolving a \\host\share path connects to that host as the signed-in user.
    parts = value.replace("\\", "/").split("/")
    if not parts[0] or ntpath.splitdrive(value)[0] or ".." in parts:
        return ""
    try:
        root = os.path.realpath(project_dir)
        full = os.path.realpath(os.path.join(root, value))
        if os.path.commonpath([root, full]) != root or not os.path.isfile(full):
            return ""
        return os.path.relpath(full, root).replace(os.sep, "/")
    except (OSError, ValueError):       # another drive, a NUL character
        return ""
