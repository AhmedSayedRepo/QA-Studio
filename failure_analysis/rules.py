"""Rules for the errors a generated test can end with.

Each rule matches wording that a framework or QA Studio's own templates write,
at a fixed place in the message: by default its first line. The rest of a
message can quote text from the page under test, and that text must not be able
to pick the verdict.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional

from .models import AnalysisResult, EvidenceType, FailureCategory, Severity, Verdict
from .ports import FailureAnalyzer


@dataclass(frozen=True)
class Rule:
    explanation: str
    recommendation: str
    verdict: Verdict = Verdict.UNKNOWN
    verdict_confidence: Optional[float] = None
    types: frozenset = frozenset()          # exception names; empty = any
    first_line: Optional[re.Pattern] = None
    anywhere: Optional[re.Pattern] = None   # only for fixed framework blocks
    absent: Optional[re.Pattern] = None
    category: Optional[FailureCategory] = None  # when it differs from the analyzer's

    def matches(self, context):
        message = context.error_message
        return ((not self.types or short_type(context) in self.types)
                and (self.first_line is None or self.first_line.search(message.split("\n", 1)[0]) is not None)
                and (self.anywhere is None or self.anywhere.search(message) is not None)
                and (self.absent is None or self.absent.search(message) is None))


class RuleAnalyzer(FailureAnalyzer):
    """The first matching rule wins."""
    category: FailureCategory
    rules: tuple = ()

    def _rule(self, context):
        return next((r for r in self.rules if r.matches(context)), None)

    def supports(self, context):
        return self._rule(context) is not None

    def analyze(self, context):
        rule = self._rule(context)
        if rule is None:
            return AnalysisResult()
        return AnalysisResult(
            category=rule.category or self.category, confidence=1.0, severity=Severity.ERROR,
            explanation=rule.explanation, recommendations=(rule.recommendation,),
            verdict=rule.verdict, verdict_confidence=rule.verdict_confidence,
            supporting_evidence=tuple(e.evidence_id for e in context.evidence
                                      if e.type in (EvidenceType.EXCEPTION, EvidenceType.SCREENSHOT)))


def short_type(context):
    return context.error_type.rsplit(".", 1)[-1]


def runtime_value(context, name):
    return next((str(a.value) for a in context.runtime if a.name == name and a.value), "")
