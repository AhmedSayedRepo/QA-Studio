"""The test could not use an element. A missing one is never blamed on the test:
the page may have changed, or the app may have lost it."""
import re

from .models import FailureCategory as C, Verdict as V
from .rules import Rule, RuleAnalyzer

_FIX = "Update this step's locator, or regenerate the story."
_LOOK = "Open the screenshot: if the element should be there, it is a bug; if the page changed, update the test."
_PW_WAIT = re.compile(r"^  - waiting for ", re.M)
_PW_FOUND = re.compile(r"^ +(?:- |\d+ × )?locator resolved to ", re.M)
# Templates and frameworks that name a missing element in their first line.
MISSING = re.compile(
    r"^(?:\w*Error: )?(?:Timed out retrying after \d+ms: )?(?:"
    r"Could not resolve step |no such element: |Expected to find element: |"
    r"No drop area |Drop target .* not found|Menu item .* was not found|"
    r"No ['\"].* control in the pagination|['\"].* was not found (?:on any page|within \d+ pages)|"
    r"Option \".*\" did not appear )")


class LocatorAnalyzer(RuleAnalyzer):
    analyzer_id = "locator"
    category = C.LOCATOR
    rules = (
        Rule("The locator matches more than one element, so the test can't tell which one to use.",
             _FIX, V.TEST_PROBLEM, .95,
             first_line=re.compile(r"^(?:Error: )?[\w.]+: (?:Error: )?strict mode violation: ")),
        Rule("The locator is not valid.", _FIX, V.TEST_PROBLEM, .95,
             types=frozenset({"InvalidSelectorException"})),
        Rule("The locator is not valid.", _FIX, V.TEST_PROBLEM, .95,
             first_line=re.compile(r"^(?:Error: )?[\w.]+: (?:Error: )?(?:Unexpected token .* while parsing |"
                                   r"SyntaxError: Failed to execute '(?:evaluate|querySelector(?:All)?)' on )")),
        Rule("The page redrew the element while the test was using it.",
             "Find the element again after the page updates, or wait for the update to end.", V.TEST_PROBLEM, .8,
             types=frozenset({"StaleElementReferenceException"})),
        Rule("The element is there but covered by something else (a pop-up, a banner, a loading layer).",
             "Open the screenshot: a layer that should have closed is a bug; an expected one needs a step to close it.",
             types=frozenset({"ElementClickInterceptedException"})),
        Rule("The element is there but covered by something else (a pop-up, a banner, a loading layer).",
             "Open the screenshot: a layer that should have closed is a bug; an expected one needs a step to close it.",
             types=frozenset({"TimeoutError"}), anywhere=re.compile(r"^ +- <.*> intercepts pointer events$", re.M)),
        Rule("The element was not found on the page.", _LOOK, types=frozenset({"NoSuchElementException"})),
        Rule("The element was not found on the page.", _LOOK, first_line=MISSING),
        Rule("The element was not found on the page.", _LOOK,
             types=frozenset({"TimeoutError"}), anywhere=_PW_WAIT, absent=_PW_FOUND),
        Rule("The element is on the page but never became ready to use (hidden, disabled or moving).", _LOOK,
             types=frozenset({"TimeoutError", "ElementNotInteractableException"}), anywhere=_PW_FOUND),
        Rule("The element is on the page but never became ready to use (hidden, disabled or moving).", _LOOK,
             types=frozenset({"ElementNotInteractableException"})),
    )
