"""'AI from story' test-case source for Automation.

The AI writes test cases and steps straight from each selected story's title
and acceptance criteria, in memory. Nothing is written to the test-management
tool: the tracker is only READ (to fetch the stories themselves).

A reviewable copy of the AI cases is saved in the project folder as
``ai-test-cases.csv``. The next run reuses a story's saved cases instead of
asking the AI again, so the generated scripts stay stable and no AI credit is
spent twice. Edit the CSV to adjust steps, or delete a story's rows (or the
whole file) to have the AI write that story's cases again.
"""
from __future__ import annotations

import concurrent.futures as _cf
import csv
import os
from collections import OrderedDict

CSV_NAME = "ai-test-cases.csv"
COLUMNS = ["Story ID", "Story Title", "Test Case ID", "Test Case Title",
           "Action", "Expected Result"]
STEP_WORKERS = 4


def csv_path(project_dir):
    return os.path.join(project_dir, CSV_NAME)


def case_id(story_id, n):
    """Stable id for the n-th (1-based) AI case of a story. Stable ids keep the
    project manifest (resume / 'keep existing') working across runs."""
    return "AI-%s-%d" % (str(story_id), n)


def _action_text(step, arabic=False):
    """Same 'Precondition / Action' text Setup writes to the tracker, so these
    steps reach the automation compiler exactly as tracker steps would."""
    pre = str(step.get("precondition") or "").strip()
    action = str(step.get("action") or "").strip()
    if not pre:
        return action
    if arabic:
        return "الشرط المسبق: %s\nالإجراء: %s" % (pre, action)
    return "Precondition: %s\nAction: %s" % (pre, action)


def to_automation_steps(ai_steps, arabic=False):
    """AI step dicts {precondition, action, expected} -> the
    [{"index", "action", "expected"}] shape the automation pipeline reads.
    Steps with neither an action nor an expected result are dropped."""
    out = []
    for st in ai_steps or []:
        if not isinstance(st, dict):
            continue
        action = _action_text(st, arabic)
        expected = str(st.get("expected") or "").strip()
        if not (action or expected):
            continue
        out.append({"index": len(out) + 1, "action": action, "expected": expected})
    return out


def load_saved(project_dir):
    """{story id: [case dicts]} from the project's ai-test-cases.csv ({} when
    the file is missing or unreadable)."""
    path = csv_path(project_dir)
    if not os.path.isfile(path):
        return {}
    stories = OrderedDict()
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                sid = str(row.get("Story ID") or "").strip()
                cid = str(row.get("Test Case ID") or "").strip()
                title = str(row.get("Test Case Title") or "").strip()
                action = str(row.get("Action") or "").strip()
                expected = str(row.get("Expected Result") or "").strip()
                if not (sid and title and (action or expected)):
                    continue
                cases = stories.setdefault(sid, OrderedDict())
                case = cases.setdefault(cid or title, {
                    "id": cid or case_id(sid, len(cases) + 1),
                    "title": title, "steps": []})
                case["steps"].append({"index": len(case["steps"]) + 1,
                                      "action": action, "expected": expected})
    except Exception:
        return {}
    return {sid: list(cases.values()) for sid, cases in stories.items()}


def save(project_dir, cases_by_story, story_titles):
    """Write every story's cases to ai-test-cases.csv. Stories already in the
    file but not in this run are kept. Returns the file path."""
    merged = OrderedDict(load_saved(project_dir))
    for sid, cases in cases_by_story.items():
        merged[str(sid)] = cases
    titles = {str(k): v for k, v in (story_titles or {}).items()}
    old_titles = _saved_story_titles(project_dir)
    os.makedirs(project_dir, exist_ok=True)
    path = csv_path(project_dir)
    tmp = path + ".tmp"
    # utf-8-sig so Excel opens Arabic text correctly.
    with open(tmp, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(COLUMNS)
        for sid, cases in merged.items():
            st = titles.get(sid) or old_titles.get(sid, "")
            for case in cases:
                for step in case.get("steps") or []:
                    w.writerow([sid, st, case.get("id", ""), case.get("title", ""),
                                step.get("action", ""), step.get("expected", "")])
    os.replace(tmp, path)
    return path


NOTE_COLUMN = "Needs Fix"


def mark_issues(project_dir, notes):
    """Fill the "Needs Fix" column of ai-test-cases.csv from {case id: note}, so
    the problems are visible in Excel. Every other cell is kept as it is."""
    path = csv_path(project_dir)
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        rows, fields = list(reader), list(reader.fieldnames or COLUMNS)
    if NOTE_COLUMN not in fields:
        if not notes:
            return
        fields.append(NOTE_COLUMN)
    for row in rows:
        row[NOTE_COLUMN] = notes.get(str(row.get("Test Case ID") or "").strip(), "")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def _saved_story_titles(project_dir):
    path = csv_path(project_dir)
    out = {}
    if not os.path.isfile(path):
        return out
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                sid = str(row.get("Story ID") or "").strip()
                if sid and sid not in out:
                    out[sid] = str(row.get("Story Title") or "").strip()
    except Exception:
        pass
    return out


def generate_story_cases(engine, story_id, title, criteria, log=None,
                         should_stop=None, existing=(), style="automation", fold=True):
    """Ask the AI for one story's test-case titles, then each case's steps.
    Uses the Automation case style (automation-ready titles and steps) and
    restores the caller's style afterwards. existing: titles not to write again.
    fold=False keeps a step's precondition apart from its action. Returns [case dicts]; a case whose
    steps fail or come back empty is skipped with a warning."""
    log = log or (lambda *a, **k: None)
    should_stop = should_stop or (lambda: False)
    prev_style = getattr(engine, "CASE_STYLE", "manual")
    engine.set_case_style(style)
    try:
        titles = engine.generate_titles(title, criteria, **({"existing_titles": list(existing)} if existing else {}),
                                        log=log, should_stop=should_stop)
        titles = [str(t).strip() for t in titles or [] if str(t).strip()]
        if not titles:
            log("Story %s: the AI returned no test cases." % story_id, "warn")
            return []
        log("Story %s: AI wrote %d test case title(s); writing steps…"
            % (story_id, len(titles)), "dim")
        arabic = bool(getattr(engine, "_is_arabic_out", lambda: False)())

        def _steps(tc_title):
            if should_stop():
                return tc_title, None
            try:
                raw = engine.generate_steps(tc_title, criteria, log=log,
                                            should_stop=should_stop)
                return tc_title, to_automation_steps(raw, arabic) if fold else [
                    s for s in raw or [] if isinstance(s, dict) and (s.get("action") or s.get("expected"))]
            except Exception as ex:   # noqa: BLE001 - one case must not end the story
                if type(ex).__name__ in ("StopRequested", "CreditBalanceError"):
                    raise
                log("Story %s: couldn't write steps for \"%s\": %s"
                    % (story_id, tc_title[:60], str(ex)[:120]), "warn")
                return tc_title, None

        cases, workers = [], getattr(engine, "ai_workers", lambda n: n)(STEP_WORKERS)
        with _cf.ThreadPoolExecutor(max_workers=min(workers, len(titles))) as ex:
            results = list(ex.map(_steps, titles))
        for tc_title, steps in results:
            if not steps:
                continue
            cases.append({"id": case_id(story_id, len(cases) + 1),
                          "title": tc_title, "steps": steps})
        return cases
    finally:
        engine.set_case_style(prev_style)


def cases_for_stories(engine, project_dir, stories, log=None, should_stop=None):
    """{story id: [case dicts]} for the fetched stories. A story with saved
    cases in ai-test-cases.csv reuses them; the others are written by the AI
    and saved to the CSV."""
    log = log or (lambda *a, **k: None)
    should_stop = should_stop or (lambda: False)
    saved = load_saved(project_dir)
    out, fresh, titles = OrderedDict(), OrderedDict(), {}
    for s in stories:
        if should_stop():
            break
        sid = str(s.id)
        title = s.fields.get("System.Title", "")
        criteria = s.fields.get("Microsoft.VSTS.Common.AcceptanceCriteria", "")
        titles[sid] = title
        if saved.get(sid):
            out[sid] = saved[sid]
            log("Story %s: reusing %d AI test case(s) saved in %s."
                % (sid, len(saved[sid]), CSV_NAME), "info")
            continue
        log("Story %s: the AI is writing test cases and steps from the story…" % sid,
            "info")
        cases = generate_story_cases(engine, sid, title, criteria, log=log,
                                     should_stop=should_stop)
        out[sid] = cases
        if cases:
            fresh[sid] = cases
    if fresh:
        path = save(project_dir, fresh, titles)
        log("Saved the AI test cases to %s (review or edit them there)." % path, "ok")
    return out


class AiOps:
    """Read-side ops for the Automation run, serving the AI cases in the same
    shape the tracker ops do. Nothing here writes anywhere."""

    SUITE_PREFIX = "ai-suite-"

    def __init__(self, stories, cases_by_story):
        self._stories = list(stories)
        self._cases = {str(k): list(v) for k, v in cases_by_story.items()}
        self._by_id = {str(c["id"]): c for cs in self._cases.values() for c in cs}

    def discover_suites(self, project, plan_id, story_ids, create_missing=False):
        return {sid: self.SUITE_PREFIX + str(sid) for sid in story_ids}

    def fetch_stories(self, story_ids):
        want = {str(i) for i in story_ids}
        return [s for s in self._stories if str(s.id) in want]

    def cases_for_suite(self, project, plan_id, suite_id):
        sid = str(suite_id)[len(self.SUITE_PREFIX):]
        return [{"workItem": {"id": c["id"], "name": c["title"]}}
                for c in self._cases.get(sid, [])]

    def case_detail(self, case_id):
        c = self._by_id.get(str(case_id)) or {}
        return c.get("title", ""), [dict(st) for st in c.get("steps") or []]

    def case_data(self, case_id):
        return []
