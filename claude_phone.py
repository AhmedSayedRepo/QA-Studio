"""The last test run in Claude on the phone, also when this PC is off.

Off until the user turns it on in Settings. Then a summary of each run started
from QA Studio goes to the claude-phone Edge Function, which Claude reads
through a custom connector with a key only this account has. The summary is what
mcp_server.py answers on this PC: totals, failed tests, steps, errors and
causes. No screenshots, keys, typed values or folder names.
"""
from __future__ import annotations

import json

import auth_supabase as auth
import store

FLAG = "claude_phone"
MAX_BYTES = 900_000             # the function takes 1 MB
FUNCTION = "claude-phone"


class Failed(Exception):
    """Why it didn't work, for the user."""


def url():
    return auth._functions_url(FUNCTION) + "/mcp"


def is_on(creds):
    return bool((creds or {}).get(FLAG))


def _post(payload):
    token = auth.access_token() if auth.configured() else None
    if not token:
        raise Failed("You're not signed in.")
    try:
        r = auth._client().post(auth._functions_url(FUNCTION), json=payload, timeout=20,
                                headers={"Authorization": "Bearer %s" % token})
        body = r.json()
    except Exception as exc:        # noqa: BLE001 - offline, or an answer that isn't JSON
        raise Failed("Network error: %s" % type(exc).__name__) from None
    if r.status_code != 200 or not isinstance(body, dict):
        said = (body.get("error") or body.get("message")) if isinstance(body, dict) else ""
        raise Failed(str(said or "HTTP %d" % r.status_code)[:160])
    return body


def snapshot(folder, creds, typed=()):
    """What leaves this PC, or None when the folder has no run."""
    import failed_tests
    import mcp_server
    target = failed_tests.target_of(folder) if folder else None
    run, items = failed_tests.load(folder, target, tuple(mcp_server._secrets(creds)) + tuple(typed)) if target else (None, [])
    if not run:
        return None
    items = items[:mcp_server.MAX_ROWS]
    data = {"summary": mcp_server.run_summary(run, items),
            "failures": [mcp_server.failure_details(run, item, n) for n, item in enumerate(items, 1)]}
    data = mcp_server.hide_secrets(data, creds)
    while data["failures"] and len(json.dumps(data).encode()) > MAX_BYTES:
        data["failures"] = data["failures"][:len(data["failures"]) // 2]
    return data


def connect(creds):
    """Turn it on, or replace the key. Returns the key: it is shown once."""
    key = _post({"action": "connect"}).get("key")
    if not key:
        raise Failed("No key came back.")
    creds[FLAG] = True
    store.save(creds)
    return key


def disconnect(creds):
    """Delete the key and the summary, then stop sending."""
    _post({"action": "disconnect"})
    creds.pop(FLAG, None)
    store.save(creds)


def send(folder, creds, typed=()):
    """Send the folder's last run. False when there is none."""
    run = snapshot(folder, creds, typed)
    if run is None:
        return False
    _post({"action": "save", "run": run})
    return True


def after_run(folder, cb):
    """Called when a run ends. Never stops or fails the run."""
    try:
        creds = store.load()
        if is_on(creds) and send(folder, creds):
            cb("The run's summary is ready for Claude on your phone.", "dim")
    except Exception as exc:        # noqa: BLE001
        cb("Couldn't send the summary for Claude on your phone: %s" % (
            exc if isinstance(exc, Failed) else type(exc).__name__), "dim")
