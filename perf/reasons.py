"""perf/reasons.py - why a request failed, in plain words.

Pure: turns JMeter's response code and message into a short key with its values.
The page translates the key (strings pfx_why_*), the report uses ENGLISH below.

Copyright (c) 2026 Ahmed Sayed. All rights reserved. Proprietary - see LICENSE.
"""
from __future__ import annotations

import re
from typing import Tuple

from .models import FailureGroup

ENGLISH = {
    "auth": "The site answered {code}: not signed in, or no permission. The sign-in in the recording may have expired.",
    "missing": "The site answered 404: this address wasn't found.",
    "limit": "The site answered 429: too many requests in a short time, so it refused more.",
    "server": "The site itself failed with error {code}.",
    "busy": "The site answered {code}: it was overloaded or a server behind it didn't answer.",
    "redirect": "The site sent the user to another page ({code}) where the recording got {expected}. "
                "This often means the user was signed out.",
    "status": "The site answered {code}, but the recording got {expected}.",
    "timeout": "The site didn't answer in time.",
    "connect": "Couldn't connect to the site. It may be down, or it stopped accepting connections.",
    "host": "The site's name wasn't found. Check the address and the network or VPN.",
    "tls": "The secure connection (HTTPS) to the site failed.",
    "closed": "The site closed the connection before it answered.",
    "content": "The page opened, but without the text it should show.",
    "slow": "The answer took longer than the limit set for this request.",
    "other": "{detail}",
}

_EXPECTED = re.compile(r"comparison:\s*([0-9\[\]]+)")


def reason(group: FailureGroup) -> Tuple[str, dict]:
    """(key in ENGLISH, values for its text)."""
    code, message = (group.code or "").strip(), (group.message or "").strip()
    low = f"{code} {message}".lower()
    if not code.isdigit():
        for key, signs in (("host", ("unknownhost",)),
                           ("timeout", ("timeout", "timed out")),
                           ("tls", ("ssl", "certificate", "handshake")),
                           ("closed", ("nohttpresponse", "connection reset", "connectionclosed",
                                       "failed to respond", "socket closed")),
                           ("connect", ("connectexception", "httphostconnect", "refused", "bindexception",
                                        "noroutetohost"))):
            if any(s in low for s in signs):
                return key, {}
        return "other", {"detail": (message or code or "No reason was given.")[:200]}
    if "text expected to contain" in low or "response data" in low:
        return "content", {}
    if "lasted too long" in low:
        return "slow", {}
    if code in ("401", "403", "407"):
        return "auth", {"code": code}
    if code == "404":
        return "missing", {}
    if code == "429":
        return "limit", {}
    if code in ("502", "503", "504"):
        return "busy", {"code": code}
    if code.startswith("5"):
        return "server", {"code": code}
    m = _EXPECTED.search(message)
    if m:
        expected = re.sub(r"[\[\]]", "", m.group(1))
        return ("redirect" if code.startswith("3") else "status"), {"code": code, "expected": expected}
    return "other", {"detail": f"{code} {message}".strip()[:200]}


def explain(group: FailureGroup) -> str:
    key, values = reason(group)
    return ENGLISH[key].format(**values)


__all__ = ["reason", "explain", "ENGLISH"]
