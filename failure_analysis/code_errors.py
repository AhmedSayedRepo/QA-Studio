"""An error thrown by code: the test's own, or the app's."""
import re

from .models import FailureCategory as C, Verdict as V
from .rules import Rule, RuleAnalyzer

_APP = re.compile(r"^(?:\w*Error: )?The following error originated from your application code, not from Cypress")
_FIX = "Regenerate the story, or fix the line the stack trace names."


class CodeErrorAnalyzer(RuleAnalyzer):
    analyzer_id = "code_error"
    category = C.TEST_CODE
    rules = (
        Rule("The app itself threw an error while the test ran.",
             "Report a bug with this error and the steps that lead to it.", V.APP_BUG, .9,
             first_line=_APP, category=C.APPLICATION),
        Rule("A part of the test project is missing.", "Run npm install in the project, then run again.",
             V.TEST_PROBLEM, .9, first_line=re.compile(r"^Error: Cannot find module ")),
        Rule("The test's own code has an error, so it stopped before checking the app.", _FIX, V.TEST_PROBLEM, .9,
             types=frozenset({"ReferenceError", "SyntaxError", "TypeError", "RangeError", "NullPointerException",
                              "ClassCastException", "IndexOutOfBoundsException", "ArrayIndexOutOfBoundsException"}),
             absent=re.compile(r"^TypeError: fetch failed")),
    )
