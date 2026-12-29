"""Diagnose a run of a generated project (run_results.load). Rules only: no AI,
no network, no retries, and the test's own result is never changed."""
from __future__ import annotations

from dataclasses import dataclass
import re
import uuid

from . import analyze_failure
from .assertion import AssertionAnalyzer
from .code_errors import CodeErrorAnalyzer
from .collector import utc_now
from .environment import BrowserAnalyzer, CredentialsAnalyzer, NetworkAnalyzer, SiteDownAnalyzer
from .locator import LocatorAnalyzer
from .models import (AnalysisResult, DiagnosticAttribute as Attr, EvidenceType, FailureAnalysis,
                     FailureCategory, FailureEvidence, Verdict)
from .registry import AnalyzerRegistry
from .timeout import TimeoutAnalyzer

MAX_FAILURES = 200
SETTLED = .8            # from here on, rules alone decide
registry = AnalyzerRegistry((SiteDownAnalyzer(), NetworkAnalyzer(), BrowserAnalyzer(), CredentialsAnalyzer(),
                             CodeErrorAnalyzer(), LocatorAnalyzer(), AssertionAnalyzer(), TimeoutAnalyzer()))

_JAVA_CLASS = re.compile(r"[a-z]\w*(?:\.\w+)+(?=\n|$)")
# ReportMailer.onFinish: "Chrome: WebDriverException - unknown error: ..."
_SETUP = re.compile(r"^(?:[\w ]{1,30}: )?(\w{1,80}(?:Exception|Error)) - ")


@dataclass(frozen=True)
class Conclusion:
    verdict: Verdict
    settled: bool               # False: a person (or the AI step) should look
    explanation: str
    recommendation: str
    category: FailureCategory


def diagnose_run(run, secrets=()):
    """One FailureAnalysis per failed test, in the run's order; a failed setup
    (every test skipped) counts as one failure of the whole run."""
    run = run or {}
    run_id = uuid.uuid4().hex
    found = []
    if run.get("setup_error"):
        message = run["setup_error"]
        named = _SETUP.match(message)
        found.append({"title": "Setup", "error": message[named.end():] if named else message,
                      "error_type": named[1] if named else ""})
    found += [t for t in run.get("tests", ()) if t["status"] == "failed"]
    out = [_diagnose(run, t, run_id, n, tuple(secrets)) for n, t in enumerate(found[:MAX_FAILURES], 1)]
    return tuple(a for a in out if a is not None)


def conclude(analysis: FailureAnalysis) -> Conclusion:
    """One answer from every finding. The surest verdict wins; two sure verdicts
    that disagree cancel out, because one of them must be wrong."""
    known = sorted((r for r in analysis.results if r.verdict != Verdict.UNKNOWN),
                   key=lambda r: -(r.verdict_confidence or 0))
    sure = [r for r in known if (r.verdict_confidence or 0) >= SETTLED]
    best = known[0] if known else analysis.results[0] if analysis.results else AnalysisResult()
    clash = len({r.verdict for r in sure}) > 1
    ai = next((r for r in known if r.analyzer_id == "ai"), None)
    bug = next((r for r in known if r.analyzer_id != "ai" and r.verdict == Verdict.APP_BUG), None)
    if ai and bug and ai.verdict != Verdict.APP_BUG:
        # Text on the page can steer the AI, so it never talks a likely bug away.
        return Conclusion(Verdict.UNKNOWN, False, "%s The AI disagrees: %s" % (bug.explanation, ai.explanation),
                          (ai.recommendations or bug.recommendations or ("",))[0], bug.category)
    return Conclusion(Verdict.UNKNOWN if clash else best.verdict, bool(sure) and not clash,
                      best.explanation, (best.recommendations or ("",))[0], best.category)


def _diagnose(run, test, run_id, number, secrets):
    steps, at = test.get("steps") or [], test.get("failed_step")
    framework = str(run.get("framework") or "").lower()
    stamp = run.get("started_at") or utc_now()
    shot = test.get("screenshot")
    return analyze_failure(
        analyzers=registry, secrets=secrets, execution_id="%s:%d" % (run_id, number), run_id=run_id,
        test_name=test.get("title", ""), test_step_id=at + 1 if at is not None else None,
        action=steps[at] if at is not None and at < len(steps) else "",
        error_type=_error_type(framework, test), error_message=test.get("error", ""), timestamp=stamp,
        duration_ms=test.get("duration_ms"),
        runtime=tuple(Attr(k, v) for k, v in (
            ("runtime", framework), ("scope", "test"), *((k, test.get(k)) for k in (
                "story", "browser", "file", "data_set", "site_down", "video")),
            ("steps", "\n".join(steps)), ("page", "\n".join(test.get("page") or ()))) if v),
        evidence=(FailureEvidence("shot", EvidenceType.SCREENSHOT, framework, stamp, reference=shot),) if shot else ())


def _error_type(framework, test):
    """A qualified name, as TimeoutAnalyzer asks for: Java's from the stack,
    otherwise the framework's own error."""
    named = _JAVA_CLASS.match(test.get("stack") or "") if framework == "selenium" else None
    if named:
        return named[0]
    if framework == "playwright" and re.match(r"Test timeout of \d+ms exceeded", test.get("error") or ""):
        return "playwright.TestTimeout"
    return "%s.%s" % (framework, test["error_type"]) if framework and test.get("error_type") else ""
