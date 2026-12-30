"""The failed tests of a generated project's last run, each with its verdict.

Read from the project folder (qa-studio-run.json and qa-studio-verdicts.json),
so runs started from an IDE show up too. The review dialog and the MCP server
both use this. Nothing here changes the project or the run's result.
"""
from __future__ import annotations

import hashlib
import json
import os
import re

import run_results
from failure_analysis.generated_tests import conclude, diagnose_run
from failure_analysis.models import Verdict
from failure_analysis.privacy import sanitize_text

VERDICTS = tuple(v.value for v in Verdict)
MAX_CORRECTIONS = 2000
_STORY = re.compile(r"^Story (\S{1,60}) \u2014 (.*)$", re.S)
_TRACKER_ID = re.compile(r"^(?:\d{1,12}|[A-Z][A-Z0-9_]{0,30}-\d{1,12})$")


def target_of(project_dir):
    """The framework that ran last in this folder, or None."""
    found = []
    for target, rel in run_results.RESULT_FILES.items():
        try:
            found.append((os.path.getmtime(os.path.join(project_dir, *rel.split("/"))), target))
        except OSError:
            pass
    return max(found)[1] if found else None


def count(project_dir, target):
    """How many tests failed in the last run. Cheap: for a button's label."""
    try:
        path = os.path.join(project_dir, *run_results.RESULT_FILES[target].split("/"))
        if os.path.getsize(path) > run_results.MAX_BYTES:
            return 0
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        return sum(t.get("status") == "failed" for t in data["tests"]) + bool(data.get("setup_error"))
    except Exception:           # no run yet, or a file someone edited
        return 0


def load(project_dir, target, secrets=()):
    """(run, items): the last run and one item per failed test."""
    secrets = tuple(secrets) + run_results.project_secrets(project_dir)
    run = run_results.load(project_dir, target, secrets=secrets)
    if not run:
        return None, []
    places = [("setup", {"title": "Setup", "error": run["setup_error"]})] if run["setup_error"] else []
    places += [(str(i), t) for i, t in enumerate(run["tests"]) if t["status"] == "failed"]
    opinions, corrections = _opinions(project_dir, target, secrets), _corrections()
    items = []
    # diagnose_run keeps this order and numbers from 1 (execution_id ends in ":n").
    for analysis in diagnose_run(run, secrets):
        place, test = places[int(analysis.context.execution_id.rsplit(":", 1)[1]) - 1]
        end = conclude(analysis)
        story = _STORY.match(test.get("story") or "")
        item = {
            "title": test.get("title") or "", "story": test.get("story") or "",
            "story_id": story[1] if story and _TRACKER_ID.match(story[1]) else "",
            "story_title": story[2] if story else test.get("story") or "",
            "browser": test.get("browser") or "", "data_set": test.get("data_set") or "",
            "steps": test.get("steps") or [], "failed_step": test.get("failed_step"),
            "error": test.get("error") or "", "page": test.get("page") or [],
            "screenshot": test.get("screenshot") or "", "video": test.get("video") or "",
            "verdict": end.verdict.value, "why": end.explanation, "next": end.recommendation, "ai": False,
            "rule_why": end.explanation,
            "category": end.category.value, "framework": run["framework"],
        }
        item.update(opinions.get(place) or {})
        item["key"] = _key(run, test)
        item["yours"] = (corrections.get(item["key"]) or {}).get("yours", "")
        items.append(item)
    return run, items


def _opinions(project_dir, target, secrets):
    """The AI's answers for this same run (the rules are simply applied again)."""
    results = os.path.join(project_dir, *run_results.RESULT_FILES[target].split("/"))
    path = os.path.join(os.path.dirname(results), "qa-studio-verdicts.json")
    try:
        if os.path.getmtime(path) < os.path.getmtime(results) - 2 or os.path.getsize(path) > run_results.MAX_BYTES:
            return {}
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        answers = dict(data["verdicts"], setup=data.get("setup"))
    except Exception:
        return {}
    out = {}
    for place, a in answers.items():
        if isinstance(a, dict) and a.get("ai") is True and a.get("verdict") in VERDICTS \
                and isinstance(a.get("why"), str):
            out[place] = {"verdict": a["verdict"], "ai": True, "why": sanitize_text(a["why"], secrets),
                          "next": sanitize_text(a["next"], secrets) if isinstance(a.get("next"), str) else ""}
    return out


# ── your own verdicts, kept on this PC to measure the analysis ──────────────

def _corrections_path():
    import store
    return os.path.join(store.CRED_DIR, "verdict_corrections.json")


def _key(run, test):
    parts = [run["started_at"], run["framework"]] + [test.get(k) or "" for k in ("file", "story", "title", "browser", "data_set")]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:24]


def _corrections():
    try:
        with open(_corrections_path(), encoding="utf-8") as f:
            data = json.load(f)
        return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def correct(item, yours):
    """Remember the user's verdict for this failure; "" takes it back."""
    data = _corrections()
    data.pop(item["key"], None)
    if yours in VERDICTS:
        data[item["key"]] = {"yours": yours, "said": item["verdict"], "ai": item["ai"], "category": item["category"],
                             "framework": item["framework"], "test": item["title"], "error": item["error"][:300]}
    item["yours"] = yours if yours in VERDICTS else ""
    path = _corrections_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(dict(list(data.items())[-MAX_CORRECTIONS:]), f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def agreement():
    """(verdicts you agreed with, verdicts you reviewed)."""
    rows = _corrections().values()
    return sum(r.get("yours") == r.get("said") for r in rows), len(rows)
