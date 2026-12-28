"""A check in the test failed: the app did something other than expected."""
import re

from .locator import MISSING
from .models import FailureCategory as C, Verdict as V
from .rules import Rule, RuleAnalyzer

_LOOK = "Compare the expected and actual values with the story: if the expectation is right, report a bug."


class AssertionAnalyzer(RuleAnalyzer):
    analyzer_id = "assertion"
    category = C.ASSERTION
    rules = (
        Rule("The page looks different from its saved picture.",
             "Open the difference image: accept it as the new baseline, or report a bug.",
             first_line=re.compile(r"^(?:\w*Error: )?Visual check failed: ")),
        Rule("The page breaks accessibility rules.", "Report the listed rules to the developers.", V.APP_BUG, .9,
             first_line=re.compile(r"^(?:\w*Error: )?Accessibility violations: ")),
        Rule("The app did not show what the test expected.", _LOOK, V.APP_BUG, .6,
             types=frozenset({"AssertionError", "AssertionFailedError"}), absent=MISSING),
        Rule("The app did not show what the test expected.", _LOOK, V.APP_BUG, .6,
             anywhere=re.compile(r"^(?:Error: )?expect\([a-z]{0,40}\)\.(?:not\.)?to[A-Z]", re.M)),
    )
