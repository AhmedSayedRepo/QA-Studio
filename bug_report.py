"""A bug report draft from one failed test (failed_tests.load). Rules only: the
user reads and edits it, and nothing is filed from here."""
from __future__ import annotations

import html
import re

SEVERITIES = ("Critical", "High", "Medium", "Low")
PARTS = (("environment", "Environment"), ("severity", "Severity"), ("preconditions", "Pre-conditions"),
         ("steps", "Steps"), ("expected", "Expected"), ("actual", "Actual"))
MAX_SUMMARY = 200
_NUMBERED = re.compile(r"^Step \d+ [\u00b7-] ")
_OPENS = re.compile(r"^Open (https?://\S+)$")
_CHECK = re.compile(r'^Verify:? (?:"([^"]+)" is (?:shown|visible|displayed)$|(.+))', re.S)
_KEY_AND_SEED = re.compile(r" step '?[\w-]+(?:\.\d+)+'?|\s+Seed=.*$", re.S)
_VALUES = (       # (expected, shown) as each framework words them
    re.compile(r"^Expected(?: \w+)?: *\"([^\"\n]{1,200})\" *\nReceived(?: \w+)?: *\"([^\"\n]{0,200})\"", re.M),
    re.compile(r"expected '[^\n]{0,300}' to (?:have|contain) (?:text|value) '([^'\n]{1,200})', but the \w+ was '([^'\n]{0,200})'"),
    re.compile(r"expected \[([^\]\n]{1,200})\] but found \[([^\]\n]{0,200})\]"),
)
_WORD = re.compile(r"\w{3,}", re.U)
_COMMON = frozenset("the and for not with was are but that this instead shows page test element".split())


def draft(run, item):
    steps = [_NUMBERED.sub("", s) for s in item["steps"]]
    at = item["failed_step"]
    failed = steps[at] if at is not None and at < len(steps) else ""
    checked = _CHECK.match(failed)
    wanted = (checked[1] or checked[2]).strip() if checked else ""
    values = next((m.groups() for m in (p.search(item["error"]) for p in _VALUES) if m), None)
    named = _control(failed)
    what = item["rule_why"].rstrip(".")
    if values:
        short = 'shows "%s" instead of "%s"' % (values[1], values[0])
    elif item["category"] == "assertion" and wanted:
        short = 'expected "%s", but it was not shown' % wanted
    elif named and what.lower().startswith("the element "):
        short = '"%s"%s' % (named, what[len("the element"):])
    else:
        short = what[:1].lower() + what[1:]
    actual = [short[:1].upper() + short[1:] + "."]
    if item["ai"]:
        actual.append(item["why"])
    first = _KEY_AND_SEED.sub("", item["error"].strip().split("\n")[0])
    if first and not values:
        actual.append("Error: %s" % re.sub(r"^(?:\w*Error|\w+Exception): ", "", first))
    if item["page"]:
        actual.append("On the page at that moment: %s" % "; ".join(item["page"][:12]))
    env = run.get("env") or {}
    site = next((m[1] for m in map(_OPENS.match, steps) if m), "")
    when = run["started_at"][:16].replace("T", " ")
    return {
        "summary": ("%s: %s" % (item["title"], short))[:MAX_SUMMARY],
        "environment": "\n".join(x for x in (
            site and "Site: %s" % site,
            "Browser: %s" % ((item["browser"] or env.get("browser") or "not recorded").capitalize()),
            env.get("os") and "System: %s" % env["os"].strip(" -"),
            "Found by: %s test%s" % (run["framework"], ", run at %s UTC" % when if when else ""),
        ) if x),
        "severity": "Medium",
        "preconditions": "Test data: %s" % item["data_set"] if item["data_set"] else "None",
        "steps": "\n".join("%d. %s" % (n, s) for n, s in enumerate(steps[:at + 1] if at is not None else steps, 1)),
        "expected": values[0] if values else wanted or ("This step works: %s" % failed if failed else "The test passes."),
        "actual": "\n".join(actual), "story_id": item["story_id"], "screenshot": item["screenshot"],
    }


def _control(step):
    """The control a step acts on: 'Click "Pay" next to Pen' -> Pay,
    'Type "x" into "Email"' -> Email."""
    m = re.search(r'\b(?:in|into) "([^"]+)"', step) or re.search(r'"([^"]+)"', step)
    return m[1] if m else ""


def to_text(bug):
    """The report as text, to paste anywhere."""
    out = ["Summary: %s" % bug["summary"]]
    for key, heading in PARTS:
        value = (bug.get(key) or "").strip()
        out.append("%s:%s%s" % (heading, "\n" if "\n" in value or key == "steps" else " ", value))
    return "\n\n".join(out)


def to_html(bug):
    return "".join("<p><b>%s</b><br>%s</p>" % (heading, html.escape((bug.get(key) or "").strip()).replace("\n", "<br>"))
                   for key, heading in PARTS)


def to_adf(bug):
    """Jira Cloud's rich text. A line break is a node; empty text is refused."""
    content = []
    for key, heading in PARTS:
        value = (bug.get(key) or "").strip()
        if not value:
            continue
        content.append({"type": "heading", "attrs": {"level": 3}, "content": [{"type": "text", "text": heading}]})
        line = []
        for part in value.split("\n"):
            line += ([{"type": "hardBreak"}] if line else []) + ([{"type": "text", "text": part}] if part else [])
        content.append({"type": "paragraph", "content": line})
    return {"type": "doc", "version": 1, "content": content}


def search_words(summary, limit=6):
    """The words of a summary worth searching for: letters and digits only."""
    words = []
    for w in _WORD.findall(summary or ""):
        if w.lower() not in _COMMON and w.lower() not in (x.lower() for x in words):
            words.append(w)
    return words[:limit]


def similar(summary, rows, limit=5):
    """The rows (each with "title") that share at least half the summary's words."""
    mine = {w.lower() for w in search_words(summary, 40)}
    scored = []
    for row in rows:
        theirs = {w.lower() for w in search_words(row.get("title"), 40)}
        if mine and theirs:
            score = len(mine & theirs) / min(len(mine), len(theirs))
            if score >= .5:
                scored.append((score, row))
    return [r for _, r in sorted(scored, key=lambda x: -x[0])[:limit]]
