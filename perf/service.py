"""perf/service.py - the application/orchestration layer.

Ties the pieces together WITHOUT importing Flet, engine, or tracker: the AI is an
injected `ai_complete`, test cases arrive as plain dicts, and the target comes
from the registry. Both the CLI and the future Flet screen call THIS, so the
pipeline is identical and fully testable headless.

case dict shape (what the app adapts a tracker TestCase into):
    {"id": "TC-1", "title": "...", "story_id": "US-9",
     "steps": [{"action": "...", "expected": "...", "data": "", "pre": ""}, ...]}

Copyright (c) 2026 Ahmed Sayed. All rights reserved. Proprietary - see LICENSE.
"""
from __future__ import annotations

import dataclasses
import inspect
import re
from collections import Counter
from typing import Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from .extract import AIExtractor, HeuristicExtractor
from .models import (DataSource, Extraction, LoadProfile, PerfResult, PerfScenario)
from .ports import (AiComplete, CancelCheck, OnEvent, PerfTarget, ProjectPaths,
                    never_cancel, noop_event)
from .registry import get_target

# Matches an optional scheme followed by the {{host}} placeholder the heuristic
# emits, e.g. "https://{{host}}" or "{{host}}" - anchored at the start.
_HOST_PLACEHOLDER = re.compile(r"^(?:https?://)?\{\{\s*host\s*\}\}", re.I)


def rebase(scenarios: List[PerfScenario], base_url: str) -> List[PerfScenario]:
    """Prefix RELATIVE request URLs (/path) and {{host}} placeholders with
    base_url, so heuristic/AI scenarios actually hit a real host. Genuinely
    absolute http(s) URLs (e.g. from a HAR) are left untouched. No-op when
    base_url is empty."""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return scenarios
    out: List[PerfScenario] = []
    for sc in scenarios:
        reqs = []
        for r in sc.requests:
            u = (r.url or "").strip()
            m = _HOST_PLACEHOLDER.match(u)
            if m:                                   # scheme+{{host}} or bare {{host}}
                path = u[m.end():]
                new_url = base + (path if path.startswith("/") else "/" + path)
            elif u.startswith(("http://", "https://")):
                new_url = u                         # real absolute URL - leave it
            else:                                   # relative /path
                new_url = base + (u if u.startswith("/") else "/" + u)
            reqs.append(dataclasses.replace(r, url=new_url))
        out.append(dataclasses.replace(sc, requests=reqs))
    return out


def _abs_host(url: str) -> Optional[str]:
    """Hostname of an absolute, untemplated URL; None for a relative or
    {{placeholder}} URL (those always target the system under test)."""
    u = (url or "").strip()
    if not re.match(r"(?i)^https?://", u):
        return None
    # Only a placeholder IN THE HOST makes the URL "the system under test"; a
    # ${x} or {{x}} in the path or query must not exempt a third-party host.
    netloc = u.split("://", 1)[1].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "{{" in netloc or "${" in netloc:
        return None
    return (urlparse(u).hostname or "").lower() or None


def _site_of(host: str) -> str:
    """Last two labels (app.example.com -> example.com): the app's own site."""
    return ".".join(host.split(".")[-2:])


def _app_hosts(scenarios: List[PerfScenario]) -> set:
    """The system under test: the site (example.com) of the host most requests
    go to. A HAR also holds third-party calls (analytics, CDNs, widgets) that
    must never get the app's credentials."""
    counts = Counter(h for sc in scenarios for r in sc.requests
                     if (h := _abs_host(r.url)))
    if not counts:
        return set()
    return {_site_of(counts.most_common(1)[0][0])}


def _gets_auth(url: str, sites: set) -> bool:
    """True for a relative/placeholder URL, or a host on one of `sites`
    (the site itself or any of its subdomains)."""
    h = _abs_host(url)
    return h is None or any(h == s or h.endswith("." + s) for s in sites)


def with_auth(scenarios: List[PerfScenario], auth_value: str,
              header: str = "Authorization",
              hosts: Optional[Iterable[str]] = None) -> List[PerfScenario]:
    """Inject an auth header (e.g. 'Bearer eyJ…') onto the requests to the system
    under test - the fix for a SANITIZED HAR whose credentials Chrome stripped.
    `hosts` limits it to those hostnames (default: the host most requests go to);
    requests to other hosts keep their headers as they were. No-op when
    auth_value is empty; an existing same-named header is overwritten."""
    v = (auth_value or "").strip()
    if not v:
        return scenarios
    allowed = {h.lower() for h in hosts} if hosts else _app_hosts(scenarios)
    out: List[PerfScenario] = []
    for sc in scenarios:
        reqs = []
        for r in sc.requests:
            if not _gets_auth(r.url, allowed):
                reqs.append(r)
                continue
            h = dict(r.headers or {})
            h[header] = v
            reqs.append(dataclasses.replace(r, headers=h))
        out.append(dataclasses.replace(sc, requests=reqs))
    return out


_AUTH_HEADER = re.compile(r"(?i)^(authorization|x-auth-token|x-access-token|x-session-token)$")
_SESSION_COOKIE = re.compile(r"(?i)sess|(^|[^a-z])sid|auth|token|jwt|remember|identity|login")


def shared_login(scenarios: List[PerfScenario]) -> List[str]:
    """Header names that carry one fixed person's sign-in from the recording, so
    every virtual user would be that same person. Empty when each user has its own
    (a {{variable}}) or nothing signs in."""
    found = set()
    for sc in scenarios:
        last: dict = {}
        for r in sc.requests:
            for k, v in (r.headers or {}).items():
                if _AUTH_HEADER.match(k) and v and "{{" not in v:
                    found.add(k.title())
            last[_abs_host(r.url)] = r
        # The import removes a cookie from the moment the journey itself gets it,
        # so one that is still sent at the end came from before the recording.
        for r in last.values():
            for k, v in (r.headers or {}).items():
                if k.lower() == "cookie" and any(
                        _SESSION_COOKIE.search(p.split("=", 1)[0]) and "csrf" not in p.lower()
                        and "xsrf" not in p.lower() and "{{" not in p for p in v.split(";")):
                    found.add("Cookie")
    return sorted(found)


def hosts(scenarios: List[PerfScenario]) -> List[str]:
    """The sites the journey calls, the busiest first."""
    counts = Counter(h for sc in scenarios for r in sc.requests if (h := _abs_host(r.url)))
    return [h for h, _n in counts.most_common()]


def trial(scenarios: List[PerfScenario], out_dir: str, target: PerfTarget,
          data: Optional[DataSource] = None, on_event: OnEvent = noop_event,
          cancel_check: CancelCheck = never_cancel) -> PerfResult:
    """One user walks the journey once, before any load. It works when every
    request got the answer the recording got (threshold_pass)."""
    quick = [dataclasses.replace(sc, requests=[
        dataclasses.replace(r, think_ms=min(r.think_ms, 500)) for r in sc.requests])
        for sc in scenarios]
    profile = LoadProfile(users=1, ramp_up_s=0, iterations=1, thresholds={"error_rate": 0.0})
    paths = target.emit(quick, profile, out_dir, data=data)
    paths.report_dir = ""
    return run(target, paths, profile, on_event=on_event, cancel_check=cancel_check)


def scenarios_from_cases(cases: List[dict],
                         ai_complete: Optional[AiComplete] = None) -> List[PerfScenario]:
    """Adapt plain test-case dicts -> PerfScenarios. Uses the AI extractor when a
    callable is supplied (validated + graceful fallback), else the offline heuristic."""
    extractor = AIExtractor(ai_complete) if ai_complete else HeuristicExtractor()
    out: List[PerfScenario] = []
    for c in cases or []:
        out.append(extractor.extract(
            case_id=str(c.get("id") or c.get("title") or "case"),
            title=str(c.get("title") or ""),
            steps=list(c.get("steps") or []),
            story_id=str(c.get("story_id") or "")))
    return out


def build_and_emit(cases: List[dict], profile: LoadProfile, out_dir: str,
                   target_name: str = "jmeter", ai_complete: Optional[AiComplete] = None,
                   data: Optional[DataSource] = None
                   ) -> Tuple[List[PerfScenario], PerfTarget, ProjectPaths]:
    """cases -> scenarios -> emitted tool project. No run (safe/offline)."""
    scenarios = scenarios_from_cases(cases, ai_complete)
    target = get_target(target_name)
    paths = target.emit(scenarios, profile, out_dir, data=data)
    return scenarios, target, paths


def parameterize(scenarios: List[PerfScenario],
                 rules: List[Tuple[str, str]]) -> List[PerfScenario]:
    """Turn captured literals into {{variables}}: each (find, replace) rule replaces
    the literal `find` with `replace` (e.g. '{{product}}') everywhere in each
    request's URL, body and header values. So a HAR/cURL value can be data-driven
    from the CSV per user. No-op when there are no rules."""
    rules = [(f, r) for f, r in (rules or []) if f]
    if not rules:
        return scenarios

    def sub(s: str) -> str:
        for find, repl in rules:
            s = (s or "").replace(find, repl)
        return s

    out: List[PerfScenario] = []
    for sc in scenarios:
        reqs = [dataclasses.replace(
            rq, url=sub(rq.url), body=sub(rq.body),
            headers={k: sub(v) for k, v in (rq.headers or {}).items()})
            for rq in sc.requests]
        out.append(dataclasses.replace(sc, requests=reqs))
    return out


def correlate(scenarios: List[PerfScenario],
              rules: List[dict]) -> List[PerfScenario]:
    """Attach response extractions (correlation). Each rule = {var, json_path|regex,
    match}: the value is pulled out of the FIRST request whose URL contains `match`
    (or the first request when `match` is empty) and saved into `var`, so LATER
    requests referencing {{var}} get a value derived at run time (e.g. a cart id or
    CSRF token). No-op when there are no rules."""
    rules = [r for r in (rules or []) if r.get("var") and (r.get("json_path") or r.get("regex"))]
    if not rules:
        return scenarios
    out: List[PerfScenario] = []
    for sc in scenarios:
        reqs = list(sc.requests)
        for rule in rules:
            match = (rule.get("match") or "").strip()
            idx = next((i for i, rq in enumerate(reqs)
                        if not match or match in (rq.url or "")), None)
            if idx is None:
                continue
            ex = Extraction(var=rule["var"], json_path=rule.get("json_path", "") or "",
                            regex=rule.get("regex", "") or "")
            rq = reqs[idx]
            reqs[idx] = dataclasses.replace(rq, extractions=list(rq.extractions) + [ex])
        out.append(dataclasses.replace(sc, requests=reqs))
    return out


def _strip_var_refs(req, var: str):
    """A copy of `req` whose url, headers and body no longer reference `var`
    (as ${var} or {{var}}), so the value is never sent with it."""
    import dataclasses as _dc
    pat = re.compile(r"\$\{\s*%s\s*\}|\{\{\s*%s\s*\}\}" % (re.escape(var), re.escape(var)))
    clean = lambda v: pat.sub("", v) if isinstance(v, str) else v
    return _dc.replace(req, url=clean(req.url),
                       headers={clean(k): clean(v) for k, v in (req.headers or {}).items()},
                       body=clean(req.body))


def with_login(scenarios: List[PerfScenario], login_request, token_var: str = "token",
               token_json_path: str = "", regex: str = "") -> List[PerfScenario]:
    """In-test login: PREPEND a login request to every scenario, extract the token
    from its response into `token_var`, and send `Authorization: Bearer {{var}}` on
    the scenario's own requests. So each virtual user logs in at run time and uses
    its own fresh token — no pre-fetching. No-op when login_request is None."""
    if login_request is None:
        return scenarios
    import dataclasses as _dc
    ex = Extraction(var=token_var, json_path=(token_json_path or ""), regex=(regex or ""))
    login = _dc.replace(login_request, extractions=list(login_request.extractions) + [ex])
    auth_hdr = {"Authorization": "Bearer {{" + token_var + "}}"}
    # The token goes only to the login host (or, for a relative login URL, the
    # host most requests go to), never to third-party hosts of the scenario.
    login_host = _abs_host(login_request.url)
    allowed = _app_hosts(scenarios) | ({_site_of(login_host)} if login_host else set())
    out: List[PerfScenario] = []
    for sc in scenarios:
        reqs = [login]
        for r in sc.requests:
            if not _gets_auth(r.url, allowed):
                # SECURITY: imported data may itself reference the token
                # (${token} or {{token}}); a third-party request never gets it.
                reqs.append(_strip_var_refs(r, token_var))
                continue
            h = dict(r.headers or {})
            h.update(auth_hdr)
            reqs.append(_dc.replace(r, headers=h))
        out.append(_dc.replace(sc, requests=reqs))
    return out


def emit_scenarios(scenarios: List[PerfScenario], profile: LoadProfile, out_dir: str,
                   target_name: str = "jmeter", data: Optional[DataSource] = None
                   ) -> Tuple[PerfTarget, ProjectPaths]:
    """Emit a tool project from ALREADY-BUILT scenarios (e.g. from a HAR import),
    skipping the prose->request extraction step. Same emit path as build_and_emit,
    so a HAR-sourced plan and a test-case-sourced plan run identically."""
    target = get_target(target_name)
    paths = target.emit(scenarios, profile, out_dir, data=data)
    return target, paths


def apply_thresholds(result: PerfResult, profile: LoadProfile) -> PerfResult:
    """Return a copy of `result` with threshold_pass evaluated (the CI gate)."""
    return dataclasses.replace(result, threshold_pass=profile.passed(result))


def run(target: PerfTarget, paths: ProjectPaths, profile: LoadProfile,
        on_event: OnEvent = noop_event, remote_hosts: str = "",
        cancel_check: CancelCheck = never_cancel) -> PerfResult:
    """Execute an emitted project and return a threshold-evaluated result.
    remote_hosts (comma/space list) drives distributed engines where supported."""
    # Capability-by-signature keeps older third-party targets compatible without
    # catching a TypeError raised *inside* their implementation.
    params = inspect.signature(target.run).parameters
    kwargs = {"on_event": on_event}
    if "remote_hosts" in params:
        kwargs["remote_hosts"] = remote_hosts
    if "cancel_check" in params:
        kwargs["cancel_check"] = cancel_check
    result = target.run(paths, **kwargs)
    result = apply_thresholds(result, profile)
    if result.errors or result.threshold_pass is False:
        try:
            from failure_analysis.integration import diagnose_performance
            result = diagnose_performance(result, profile)
        except Exception:
            try:
                from diag_log import log
                log("failure_analysis performance_integration_error")
            except Exception:
                pass
    return result


__all__ = ["scenarios_from_cases", "build_and_emit", "emit_scenarios",
           "rebase", "with_auth", "parameterize", "correlate", "with_login",
           "apply_thresholds", "run", "trial", "hosts", "shared_login"]
