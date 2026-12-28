"""regression.py — Regression Plan tab for QA Studio.

Builds a regression plan from an existing sprint + selected user stories,
estimates effort from the test cases that ALREADY exist in the chosen test plan
(reference-only — nothing is generated), balances work across named resources,
and exports to Word / Excel / JSON / PDF.

Integration hooks live in main.py (import, T.NAV registration, rail clickable,
render routing). Shared UI helpers and the theme are reused from main.py via a
deferred import so there is no circular import at load time.
"""
import os, re, json, threading
import strings
import time as _time
import contextlib as _ctxlib

# ── Lightweight perf logging ────────────────────────────────────────────────
# The app runs under pythonw.exe (no console), so prints are invisible. Instead
# we APPEND timings to a log file next to the app: "qa_perf.log". On by default;
# set QASTUDIO_PERF=0 to silence. Use this to find the real hotspot behind UI
# slowness (build_rows, table refresh, full render). One perf_counter() pair per
# block when enabled.
_PERF_ON = os.environ.get("QASTUDIO_PERF", "1") != "0"
try:
    _PERF_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qa_perf.log")
    if os.environ.get("QA_HOSTED"):   # the app folder is shared by hosted users
        _PERF_LOG = os.path.join(os.path.expanduser("~"), ".qa_tool", "qa_perf.log")
except Exception:
    import platform_caps as _pc_dir
    _PERF_LOG = os.path.join(_pc_dir.app_data_dir(), "qa_perf.log")

def _perf_log(msg):
    if not _PERF_ON:
        return
    try:
        with open(_PERF_LOG, "a", encoding="utf-8") as _fh:
            _fh.write(f"{_time.strftime('%H:%M:%S')}  {msg}\n")
    except Exception:
        pass

@_ctxlib.contextmanager
def _perf(label):
    if not _PERF_ON:
        yield
        return
    _t0 = _time.perf_counter()
    try:
        yield
    finally:
        _perf_log(f"{label}: {(_time.perf_counter() - _t0) * 1000:.0f} ms")
from datetime import datetime

import flet as ft
import theme as T
import engine as E
import backend_setup
import image_assets
import motion
from ui import hover_field

# ── Effort model (HARDCODED — change here if your team's numbers differ) ───────
AVG_MINUTES_PER_CASE = 8          # manual execution time per existing test case
# Stories with NO test cases still need regression time: their case count is
# ESTIMATED from story size (same content units as Sprint Plan: acceptance
# criteria words count most, then description, then title) and shown as "~N".
EST_UNITS_PER_CASE = 30           # ~one testable rule per 30 weighted words
EST_MIN_CASES = 1                 # even an empty story gets one check
EST_MAX_CASES = 20                # cap so one essay-length story can't dominate
DEFAULT_PRIORITY     = 3          # used when a story has no ADO priority set
PRIORITY_BOOST = {1: 1.30, 2: 1.15, 3: 1.00, 4: 0.90}
WORK_DAY_HOURS = 8                # hours/day used to convert estimated effort to days
_PRI_FULL = {1: "P1 (highest)", 2: "P2", 3: "P3", 4: "P4 (lowest)"}


def _digits_only():
    """Numeric-only input filter so count fields reject letters/symbols."""
    try:
        return ft.NumbersOnlyInputFilter()
    except Exception:
        try:
            return ft.InputFilter(regex_string=r"[0-9]", allow=True)
        except Exception:
            return None


def _keep_scroll(app, off):
    """Re-assert a scroll offset after an in-place table rebuild so collapse /
    pagination doesn't jump when the visible content height changes.

    Unlike the old Generate-button bug (see DEV_ROADMAP cont'd #21), this
    capture-then-reapply is safe from the "transient shrink clobbers
    app._scroll_offset" trap: `off` is captured by the caller BEFORE the
    rebuild and closed over here, not re-read from app._scroll_offset on each
    retry, so even if an in-between clamp fires on_scroll and overwrites the
    live value, every shot below still re-asserts the ORIGINAL correct one.

    The retry window itself needed widening, though: qa_perf_installed.log
    shows `table.flet_update` alone taking up to ~550 ms on a large plan
    (414+ stories), while the old shots stopped at 160 ms — the last retry
    could fire before Flutter had even finished laying out the new rows,
    so a big page-flip/collapse on a large plan could still show a residual
    jump. Extended to 0.5 s with a perf-logged last attempt so this is
    verifiable next time instead of assumed."""
    if not off:
        return
    col = getattr(app, "_left_scroll", None)
    if col is None:
        return

    def _do(final=False):
        try:
            col.scroll_to(offset=off, duration=0)
            if final:
                _perf_log(f"_keep_scroll: final restore to offset={off} applied")
        except Exception as ex:
            if final:
                _perf_log(f"_keep_scroll: final restore RAISED: {ex}")
    try:
        app.ui_safe(_do)
    except Exception:
        pass
    # Delayed shots so the reassert survives a layout that settles a frame
    # (or several) later — widened past the worst observed table.flet_update
    # cost (~550 ms) rather than the old 160 ms ceiling.
    for _d in (0.05, 0.16, 0.5):
        _final = (_d == 0.5)
        try:
            threading.Timer(_d, lambda f=_final: app.ui_safe(lambda: _do(f))).start()
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════════════════
#  DISK CACHE  — persist the per-project suite/count/meta/feature caches so the
#  FIRST generate after an app restart is fast (no ~90 s recount) when nothing in
#  Azure changed. The "Regenerate" button force-refreshes, so stale data always
#  has an escape hatch. Keyed by project; JSON (int keys stored as strings).
# ═══════════════════════════════════════════════════════════════════════════════
import platform_caps as _pc_dir
_CACHE_DIR = _pc_dir.app_data_dir()   # writable on mobile too (see helper)
_CACHE_FILE = os.path.join(_CACHE_DIR, "reg_cache.json")


def _sid(x):
    """Canonical story-identity key (see ADR-001).

    Story ids are a different TYPE per backend — an integer work-item id on
    Azure (101048), a string issue KEY on Jira/Xray ("SCRUM-1"). This layer
    used to int()-cast them as dict keys and comparisons, which crashes on a
    Jira key. Canonicalising to a stripped string gives ONE identity form both
    backends key/compare on identically; a numeric-string id is still a valid
    Azure REST path value and JSON already persists dict keys as strings, so
    Azure round-trips unchanged. `int()` on a story id is never correct here —
    use this instead. (int() stays for genuine integers: sprint numbers,
    facet counts, pixels.)"""
    return str(x).strip()


def _cache_key(app):
    """Disk/session namespace for the regression caches: BACKEND + project.

    Project alone is not enough. `_reg_case_count_cache` is keyed by bare
    suite id and `_reg_suite_cache` by bare plan id — and an Azure suite id and
    a TestRail section id are both small ints, so the SAME project run under
    Azure and then under Azure→TestRail collides: the hybrid is served Azure's
    counts for identically-numbered TestRail sections. Because these caches are
    written to disk, that wrong answer also survives a restart, and the whole
    point of the cache (regenerate costs zero network) means it is never
    naturally refreshed. Namespacing by backend keeps each one's numbers apart.
    """
    return f"{backend_setup.active(getattr(app, 'creds', {}) or {})}::" \
           f"{getattr(app, 'project', None) or ''}"


def _cache_load(app):
    """Load the saved caches for the current backend+project once."""
    proj = getattr(app, "project", None)
    if not proj:
        return
    key = _cache_key(app)
    if getattr(app, "_reg_cache_loaded_project", None) == key:
        return
    app._reg_cache_loaded_project = key
    # Reset first so switching projects never carries another project's caches.
    app._reg_case_count_cache = {}
    app._reg_meta_cache = {}
    app._reg_suite_cache = {}
    app._reg_feature_name_cache = {}
    app._reg_story_features = {}
    try:
        with open(_CACHE_FILE, "r", encoding="utf-8") as f:
            d = (json.load(f) or {}).get(key) or {}
        # Keys are canonical story-id strings (see _sid / ADR-001). The suite
        # cache is keyed by PLAN id (an int on Azure, an issue id on Jira) — the
        # inner map by suite id; both stay ints where numeric. Only STORY-id
        # keys move to _sid.
        app._reg_case_count_cache = {int(k): v for k, v in d.get("counts", {}).items()}
        app._reg_meta_cache = {_sid(k): v for k, v in d.get("meta", {}).items()}
        app._reg_suite_cache = {int(k): {_sid(sk): sv for sk, sv in v.items()}
                                for k, v in d.get("suites", {}).items()}
        app._reg_feature_name_cache = {_sid(k): v
                                       for k, v in d.get("fnames", {}).items()}
        app._reg_story_features = {_sid(k): tuple(v)
                                   for k, v in d.get("features", {}).items()}
    except Exception:
        pass


def _cache_save(app):
    """Persist the current backend+project's caches to disk (best-effort)."""
    proj = getattr(app, "project", None)
    if not proj:
        return
    key = _cache_key(app)      # MUST match _cache_load's namespace
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        try:
            with open(_CACHE_FILE, "r", encoding="utf-8") as f:
                allp = json.load(f) or {}
        except Exception:
            allp = {}
        allp[key] = {
            "counts": {str(k): v for k, v
                       in (getattr(app, "_reg_case_count_cache", {}) or {}).items()},
            "meta": {str(k): v for k, v
                     in (getattr(app, "_reg_meta_cache", {}) or {}).items()},
            "suites": {str(k): {str(sk): sv for sk, sv in v.items()} for k, v
                       in (getattr(app, "_reg_suite_cache", {}) or {}).items()},
            "fnames": {str(k): v for k, v
                       in (getattr(app, "_reg_feature_name_cache", {}) or {}).items()},
            "features": {str(k): list(v) for k, v
                         in (getattr(app, "_reg_story_features", {}) or {}).items()},
        }
        with open(_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(allp, f)
    except Exception:
        pass


def clear_caches(app):
    """Clear the in-memory AND on-disk regression/sprint caches (case counts,
    work-item meta, suites, feature names). Safe to call any time — the caches
    are just a speed-up and are rebuilt from Azure on the next generate."""
    for attr in ("_reg_case_count_cache", "_reg_meta_cache", "_reg_suite_cache",
                 "_reg_feature_name_cache", "_reg_story_features", "_reg_plan_cache",
                 "_cp_sprint_story_cache", "_story_dto_cache"):
        try:
            setattr(app, attr, {})
        except Exception:
            pass
    app._reg_cache_loaded_project = None
    try:
        if os.path.exists(_CACHE_FILE):
            with open(_CACHE_FILE, "w", encoding="utf-8") as f:
                f.write("{}")
    except Exception:
        pass


def set_perf(on):
    """Enable/disable appending timings to qa_perf.log at runtime."""
    global _PERF_ON
    _PERF_ON = bool(on)
    return _PERF_ON


def perf_on():
    return bool(_PERF_ON)


# ═══════════════════════════════════════════════════════════════════════════════
#  DATA GATHERING  (Azure DevOps — reference existing only)
# ═══════════════════════════════════════════════════════════════════════════════
_STORY_DTO_TTL = 600     # seconds a fetched Jira story is reused across steps


def _story_dtos(app, ids):
    """Non-Azure Story DTOs for `ids`, fetched ONCE and shared: Sprint Plan's
    meta (state/epic) and its text (for the AI) both need the same stories and
    ran two identical full fetches side by side. A lock makes the second
    caller wait for the first instead of fetching again; entries live
    _STORY_DTO_TTL seconds so a later Regenerate still sees fresh data."""
    import threading as _th
    lock = getattr(app, "_story_dto_lock", None)
    if lock is None:
        lock = app._story_dto_lock = _th.Lock()
    with lock:
        cache = getattr(app, "_story_dto_cache", None)
        if cache is None:
            cache = app._story_dto_cache = {}
        now = _time.time()
        want = [_sid(i) for i in ids if i]
        missing = [i for i in want
                   if i not in cache or now - cache[i][0] > _STORY_DTO_TTL]
        if missing:
            backend = backend_setup.get_backend(app)
            from tracker.models import Ref
            for st in backend.fetch_stories([Ref(id=str(i), key=str(i))
                                             for i in missing]) or []:
                cache[_sid(st.ref.key or st.ref.id)] = (now, st)
        return [cache[i][1] for i in want if i in cache]


def _fetch_meta(app, ids):
    """Fetch work item metadata with per-story caching (fast on re-generate)."""
    cache = getattr(app, "_reg_meta_cache", {})
    missing = [i for i in ids if i not in cache]
    if missing and not backend_setup.reads_stories_from_azure(getattr(app, "creds", {}) or {}):
        # Non-Azure: fill from the backend's own story fetch instead of building
        # a dev.azure.com work-items URL here. Priority has no cross-backend
        # equivalent, so it falls back to DEFAULT_PRIORITY — exactly what the
        # Azure path does when the field is absent — rather than being faked.
        try:
            # Pre-warm the feature-NAME cache from the epic carried inline on the
            # Story DTO, so _fetch_feature_names resolves the group titles with no
            # extra round-trip (the epic key+name came back with the story).
            _fnc = getattr(app, "_reg_feature_name_cache", None)
            if _fnc is None:
                _fnc = app._reg_feature_name_cache = {}
            for st in _story_dtos(app, missing):
                # Key by the canonical id (issue KEY on Jira, work-item id on
                # Azure) matching what callers pass in — never int(), which
                # dropped every Jira story here (see _sid / ADR-001).
                _key = _sid(st.ref.key or st.ref.id)
                # Parent Epic → the "Feature" the plan groups by. The Jira adapter
                # puts the epic key/name on the Story (team-managed parent); Azure
                # uses its own System.Parent path above. None → "No Feature", as
                # before, when the story has no resolvable parent epic.
                _epic = _sid(getattr(st, "epic_id", "") or "") or None
                cache[_key] = {"title": getattr(st, "title", "") or "",
                               "state": getattr(st, "state", "") or "Unknown",
                               "priority": DEFAULT_PRIORITY, "parent_id": _epic}
                _en = getattr(st, "epic_name", "") or ""
                if _epic and _en:
                    _fnc[_epic] = _en
        except Exception as _ex:
            # Was a silent pass: a failed fetch left every story "Unknown"
            # with no epic ("No Feature") and nothing said why.
            try:
                import diag_log
                diag_log.log("regression._fetch_meta (non-Azure)", _ex)
            except Exception:
                pass
        app._reg_meta_cache = cache
        return {i: cache.get(i, {}) for i in ids}
    if missing:
        org, proj = E.AZURE_ORG, app.project
        for i in range(0, len(missing), 200):
            batch = missing[i:i + 200]
            joined = ",".join(map(str, batch))
            url = (f"https://dev.azure.com/{org}/{proj}/_apis/wit/workitems"
                   f"?ids={joined}"
                   f"&fields=System.Id,System.Title,System.State,"
                   f"Microsoft.VSTS.Common.Priority,System.Parent&api-version=7.0")
            try:
                data = E._azure_get(url)
            except Exception:
                data = {}
            for w in data.get("value", []):
                f = w.get("fields", {})
                try:
                    pri = int(f.get("Microsoft.VSTS.Common.Priority", DEFAULT_PRIORITY)
                              or DEFAULT_PRIORITY)
                except Exception:
                    pri = DEFAULT_PRIORITY
                cache[_sid(w["id"])] = {"title": f.get("System.Title", ""),
                                        "state": f.get("System.State", "Unknown"),
                                        "priority": pri,
                                        "parent_id": f.get("System.Parent")}
        app._reg_meta_cache = cache
    return {i: cache.get(i, {}) for i in ids}


def _fetch_feature_names(app, parent_ids):
    """Feature (parent work-item) titles, cached per id on app._reg_feature_name_cache
    so re-selecting plans / re-generating never re-requests a name we already have."""
    # Canonicalise feature/parent ids (see _sid / ADR-001) so the cache keys
    # match build_rows' _sid(parent_id) lookups on every backend.
    ids = [_sid(i) for i in parent_ids if i]
    if not ids:
        return {}
    cache = getattr(app, "_reg_feature_name_cache", None)
    if cache is None:
        cache = {}
        app._reg_feature_name_cache = cache
    names = {i: cache[i] for i in ids if i in cache}
    missing = [i for i in ids if i not in cache]
    if missing and not backend_setup.reads_stories_from_azure(getattr(app, "creds", {}) or {}):
        # Non-Azure: resolve parent/feature titles through the backend rather
        # than a dev.azure.com work-items URL. Anything the backend can't
        # resolve is simply left out — callers already fall back to the id.
        try:
            backend = backend_setup.get_backend(app)
            from tracker.models import Ref
            for st in backend.fetch_stories([Ref(id=str(i), key=str(i))
                                             for i in missing]) or []:
                _key = _sid(st.ref.key or st.ref.id)
                nm = getattr(st, "title", "") or _key
                names[_key] = nm
                cache[_key] = nm
        except Exception:
            pass
        return names
    if missing:
        org = E.AZURE_ORG
        for i in range(0, len(missing), 200):
            batch = missing[i:i + 200]
            joined = ",".join(map(str, batch))
            # ORG-level (NO project in the path). A story's parent Feature very
            # often lives in a DIFFERENT project (a portfolio/parent project),
            # and the old project-scoped query returned NOTHING for those — so
            # feature_id resolved but the NAME came back empty and every story
            # fell under "No Feature" (diagnosed live: 447/454 feature_ids, 0/454
            # names). The org-level work-items batch resolves ids across every
            # project the user can read, so cross-project Feature titles come
            # back. In-project ids are unaffected. (errorPolicy=omit so one
            # missing/forbidden id can't 404 the whole batch.)
            url = (f"https://dev.azure.com/{org}/_apis/wit/workitems"
                   f"?ids={joined}&fields=System.Id,System.Title"
                   f"&errorPolicy=Omit&api-version=7.0")
            try:
                data = E._azure_get(url)
            except Exception:
                data = {}
            for w in data.get("value", []):
                if not isinstance(w, dict):
                    continue           # errorPolicy=Omit yields null entries
                f2 = w.get("fields", {})
                nm = f2.get("System.Title", str(w["id"]))
                names[_sid(w["id"])] = nm
                cache[_sid(w["id"])] = nm
            # Every caller runs off the UI thread. Yield the GIL each batch so a
            # large background resolve can't monopolize it and freeze the plan
            # table's collapse / pagination for the minute-or-two it runs.
            _time.sleep(0.04)
    return names


def _resolve_reg_features(app, stories, gen=None):
    """Resolve each story's parent → Feature (id + title), cache it, and tag the
    stories with feature_id/feature_name. Called from _reload_plan_stories DURING
    story load (so it's covered by the 'Loading stories…' wait) instead of as a
    separate background pass — by Generate time the caches are warm, so build_rows
    does no feature network and nothing lingers to freeze the plan table later.
    Aborts early if the selection changed (gen token)."""
    try:
        feat_cache = dict(getattr(app, "_reg_story_features", {}) or {})
        sids = [_sid(s["id"]) for s in stories if _sid(s["id"]) not in feat_cache]
        if not sids:
            return
        if not backend_setup.reads_stories_from_azure(getattr(app, "creds", {}) or {}):
            return          # parent/feature hierarchy is an Azure-only concept here
        org, proj = E.AZURE_ORG, app.project
        parent_map = {}
        for i in range(0, len(sids), 200):
            if gen is not None and gen != getattr(app, "_reg_stories_gen", gen):
                return                  # selection changed -> stop
            joined = ",".join(map(str, sids[i:i + 200]))
            url = (f"https://dev.azure.com/{org}/{proj}/_apis/wit/workitems"
                   f"?ids={joined}&fields=System.Id,System.Parent&api-version=7.0")
            try:
                data = E._azure_get(url)
            except Exception:
                data = {}
            for w in data.get("value", []):
                pid2 = w.get("fields", {}).get("System.Parent")
                if pid2:
                    parent_map[_sid(w["id"])] = _sid(pid2)
            _time.sleep(0.04)           # yield GIL during the load
        names = _fetch_feature_names(app, list(set(parent_map.values())))
        for sid, pid2 in parent_map.items():
            feat_cache[sid] = (pid2, names.get(pid2, ""))
        app._reg_story_features = feat_cache
        for s in stories:
            fdata = feat_cache.get(_sid(s["id"]), (None, ""))
            s["feature_id"] = fdata[0]
            s["feature_name"] = fdata[1]
    except Exception:
        pass


def _cp_plain(html):
    s = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", s).strip()


def _cp_fetch_fields(app, ids):
    """Batch-fetch Title/Description/AcceptanceCriteria (plain-text) for a
    list of work-item ids via raw REST (this module doesn't use the SDK
    work-item client _resolve_ac_links relies on in engine.py — same idea,
    reimplemented over E._azure_get's batching instead). Returns
    {id: {"title","desc","crit"}}; missing/failed ids are just absent."""
    ids = [_sid(i) for i in ids if i]
    if not ids:
        return {}
    if not backend_setup.reads_stories_from_azure(getattr(app, "creds", {}) or {}):
        # Non-Azure: pull title/description/acceptance-criteria from the backend's
        # own story fetch so complexity scoring has REAL content. Jira/Xray have
        # no dev.azure.com work-items endpoint, so this used to return {} — which
        # left every story at the 1.0-unit default and made the Sprint-Plan
        # estimate a flat equal split regardless of content (a story with empty
        # acceptance criteria scored the same as a rich one). The DTO carries
        # description/acceptance_criteria as HTML (Jira ADF → html), so _cp_plain
        # strips it to word-countable text exactly like the Azure branch.
        out = {}
        try:
            for st in _story_dtos(app, ids):
                key = _sid(st.ref.key or st.ref.id)
                out[key] = {
                    "title": getattr(st, "title", "") or "",
                    "desc": _cp_plain(getattr(st, "description", "") or ""),
                    "crit": _cp_plain(getattr(st, "acceptance_criteria", "") or ""),
                }
        except Exception as _ex:
            # Was a silent pass: no story text means the AI is never asked
            # ("AI scored 0/0") and every story gets the same flat estimate.
            try:
                import diag_log
                diag_log.log("regression._cp_fetch_fields (non-Azure)", _ex)
            except Exception:
                pass
        return out
    org, proj = E.AZURE_ORG, app.project
    flds = ("System.Id,System.Title,System.Description,"
            "Microsoft.VSTS.Common.AcceptanceCriteria")
    out = {}
    for i in range(0, len(ids), 200):
        batch = ids[i:i + 200]
        url = (f"https://dev.azure.com/{org}/{proj}/_apis/wit/workitems"
               f"?ids={','.join(map(str, batch))}&fields={flds}&api-version=7.0")
        try:
            data = E._azure_get(url)
        except Exception:
            data = {}
        for w in data.get("value", []):
            f = w.get("fields", {})
            out[_sid(w["id"])] = {
                "title": f.get("System.Title", "") or "",
                "desc": _cp_plain(f.get("System.Description", "")),
                "crit": _cp_plain(f.get("Microsoft.VSTS.Common.AcceptanceCriteria", "")),
            }
        _time.sleep(0.05)   # background; yield GIL so the Sprint table stays responsive
    return out


def _fetch_cp_complexity(app, ids):
    """Rough 'amount of work' units per story from its CONTENT — acceptance
    criteria (weighted most), description, and title word counts. Lets the sprint
    estimate reflect each story's complexity/size instead of a random number.
    Returns (units, texts): units={story_id: units(float)}, falls back to {}
    on error; texts={story_id: {"title","desc","crit"}} (AC-link-resolved,
    see below) is also returned so _fetch_cp_ai_complexity can reuse the same
    fetched text instead of hitting Azure DevOps a second time."""
    texts = _cp_fetch_fields(app, ids)
    if not texts:
        return {}, {}

    # Some stories' AC field is just a pasted link to another story ("same
    # requirements as <link>") instead of restating the rules — same blind
    # spot already fixed for test-case generation (engine.py's
    # _resolve_ac_links). Left alone, a story like that scores as trivially
    # simple by word count no matter how complex the linked story actually
    # is. Reuses engine.py's link regex (E._AC_WI_LINK_RE) so both features
    # recognize the same link formats; fetches the referenced stories' own
    # AC via the same REST batching above rather than the SDK client
    # _resolve_ac_links uses, since this module doesn't connect the SDK.
    link_map, referenced = {}, set()
    for sid, t in texts.items():
        found = []
        for m in E._AC_WI_LINK_RE.finditer(t["crit"]):
            wid = m.group(1) or m.group(2)
            if not wid:
                continue
            wid = _sid(wid)
            if wid != sid and wid not in found:
                found.append(wid)
            if len(found) >= 3:
                break
        if found:
            link_map[sid] = found
            referenced.update(found)
    if referenced:
        missing = referenced - set(texts.keys())
        linked = _cp_fetch_fields(app, list(missing)) if missing else {}
        linked.update({w: texts[w] for w in referenced if w in texts})  # already-fetched ones
        for sid, wids in link_map.items():
            extra = "\n\n".join(
                f"[Referenced story #{w} — {linked[w]['title']}]\n{linked[w]['crit']}"
                for w in wids if w in linked and linked[w]["crit"])
            if extra:
                texts[sid]["crit"] = (texts[sid]["crit"] + "\n\n" + extra).strip()

    units = {}
    for sid, t in texts.items():
        u = (len(t["crit"].split()) * 1.0
             + len(t["desc"].split()) * 0.4
             + len(t["title"].split()) * 0.2)
        units[sid] = max(1.0, u)
    return units, texts


# ── AI-based complexity scoring (augments, never replaces, the word-count
# heuristic above) ───────────────────────────────────────────────────────────
# Design consulted with Claude Fable 5: a weak/free-tier model is far more
# reliable at COUNTING objective facets in a story's text (mechanical
# pattern-matching) than at directly judging "how complex is this, 1-10"
# (abstract self-applied judgment, the same class of unreliability behind
# this app's other prompt fixes). So the model only ever counts; the actual
# score is computed deterministically in Python from those counts
# (_cp_facet_score), which is what makes scores comparable across
# independently-scored CHUNKS of the sprint even though no single AI call
# ever sees the whole sprint or knows about hours/min/max.
_CP_CHUNK_SIZE = 10   # stories per AI call — big enough to keep call count low
                      # for a large sprint, small enough to avoid truncation/
                      # attention dilution on a weak model (Fable's rec)
_CP_AI_WORKERS = 2                # free/local providers (rate limits, one GPU)
_CP_AI_WORKERS_PAID = 6           # hosted paid APIs handle parallel calls fine:
                                  # 266 stories = 27 calls, ~14 rounds at 2 vs 5 at 6
_CP_AI_LOW_CONCURRENCY = {"ollama", "groq", "cerebras", "nvidia", "openrouter"}


def _cp_ai_workers():
    prov = (getattr(E, "AI_PROVIDER", "") or "").lower()
    return _CP_AI_WORKERS if prov in _CP_AI_LOW_CONCURRENCY else _CP_AI_WORKERS_PAID
_CP_FACET_WEIGHTS = {"rules": 1.0, "surfaces": 1.5, "actors": 0.5, "negatives": 0.75}
_CP_FACET_CAPS = {"rules": 25, "surfaces": 5, "actors": 10, "negatives": 15}


def _cp_facet_prompt(chunk):
    """chunk: list of (story_id, {"title","desc","crit"}). The model is
    deliberately never told about hours, min/max, or other chunks — only
    asked to count objective facets in the text it's given, so its output is
    comparable across independently-run chunks by construction."""
    lines = []
    for sid, t in chunk:
        title = (t.get("title") or "")[:200]
        desc = " ".join((t.get("desc") or "").split()[:80])
        crit = " ".join((t.get("crit") or "").split()[:150])
        lines.append(f"### Story {sid}\nTitle: {title}\nDescription: {desc}\n"
                     f"Acceptance criteria: {crit}\n")
    stories_block = "\n".join(lines)
    ids_list = ", ".join(str(sid) for sid, _ in chunk)
    return f"""
You analyze user stories to count objective complexity facets. Do NOT estimate
hours, story points, or a difficulty rating — only count what is literally
stated or clearly implied by the text below.

For EACH story, count:
- rules: number of distinct testable rules/behaviors in the acceptance criteria
- surfaces: number of distinct layers touched (UI, API, database, external
  system, background job) — count each layer once even if mentioned twice
- actors: number of distinct user roles/personas involved
- negatives: number of error/edge/permission/validation cases stated or
  clearly implied
- ambiguous: true if the acceptance criteria is missing, vague, or defers to
  another document with no real detail of its own, else false

Stories:
{stories_block}

Return ONLY a JSON array with exactly one object per story, using these
exact ids: {ids_list}
Format: [{{"id": <id>, "rules": <int>, "surfaces": <int>, "actors": <int>, "negatives": <int>, "ambiguous": <bool>}}]
"""


def _cp_facet_score(rec):
    def _clamp(key, v):
        try:
            v = int(v)
        except Exception:
            v = 0
        return max(0, min(_CP_FACET_CAPS[key], v))
    rules = _clamp("rules", rec.get("rules", 0))
    surfaces = _clamp("surfaces", rec.get("surfaces", 0))
    actors = _clamp("actors", rec.get("actors", 0))
    negatives = _clamp("negatives", rec.get("negatives", 0))
    ambiguous = bool(rec.get("ambiguous", False))
    return (rules * _CP_FACET_WEIGHTS["rules"] + surfaces * _CP_FACET_WEIGHTS["surfaces"]
            + actors * _CP_FACET_WEIGHTS["actors"] + negatives * _CP_FACET_WEIGHTS["negatives"]
            + (2.0 if ambiguous else 0.0))


_CP_THIN_WORDS = 8     # same bar as _fetch_cp_ai_complexity's title-only guard


def _cp_unscored_reasons(texts, ai_scores):
    """Why stories got no AI score, from their ACTUAL text:
    "thin"  — under _CP_THIN_WORDS words of description + acceptance criteria;
              the AI could only guess from the title, so its score is
              discarded on purpose (fix: add acceptance criteria in Jira).
    "other" — the AI returned nothing usable for them.
    Both fall back to the size heuristic."""
    thin, other = [], []
    for sid, t in (texts or {}).items():
        if sid in (ai_scores or {}):
            continue
        words = (len(((t or {}).get("crit") or "").split())
                 + len(((t or {}).get("desc") or "").split()))
        (thin if words < _CP_THIN_WORDS else other).append(sid)
    return {"thin": sorted(thin), "other": sorted(other)}


def _cp_keys_txt(keys, limit=6):
    keys = list(keys or [])
    return ", ".join(keys[:limit]) + (f" +{len(keys) - limit}" if len(keys) > limit else "")


def _fetch_cp_ai_complexity(app, texts, progress=None):
    """Returns {story_id: ai_score} — missing ids simply mean 'no AI signal
    for this one,' handled by _cp_blend_complexity falling back to the
    heuristic alone for those. Best-effort and fully non-fatal throughout:
    any chunk that fails to call/parse, or whose response looks unreliable,
    is discarded for those ids rather than trusted — same "distrust,
    silently fall back" philosophy as this app's other AI backstops."""
    ids = list(texts.keys())
    if not ids:
        return {}
    chunks = [ids[i:i + _CP_CHUNK_SIZE] for i in range(0, len(ids), _CP_CHUNK_SIZE)]
    out = {}
    lock = threading.Lock()

    def _do_chunk(chunk_ids):
        chunk = [(sid, texts[sid]) for sid in chunk_ids]
        prompt = _cp_facet_prompt(chunk)
        try:
            # ~400 tokens/story (+overhead) so a full chunk's JSON is never
            # truncated; a flat 1536 cut off the last ~1 story per 10-story
            # chunk, which is the "scored 18 of 20" (2 always missing) case.
            _mt = min(8000, max(1536, 400 * len(chunk_ids) + 512))
            # want_json OFF: Groq's json_object mode 400s on the top-level
            # JSON array this prompt asks for; parse_json_robust handles the
            # plain/fenced reply, so we don't need strict provider JSON mode.
            raw = E.ai_complete(prompt, max_tokens=_mt,
                                usage_tag="sprint_plan_complexity")
            data = E.parse_json_robust(raw)
            if isinstance(data, dict):
                # Models return one of THREE shapes; accept all, not just the
                # array the prompt asked for (robustness beats assuming format):
                #  (a) a wrapper around the array:  {"stories": [ {...}, ... ]}
                #  (b) a MAP of id -> facets:        {"SCRUM-1": {...}, ...}
                #      — Cerebras/Llama-style models emit this; it was silently
                #        dropped as a non-list, so the AI never contributed (all
                #        stories fell back to the heuristic, ai=None). Confirmed
                #        live from the raw reply.
                #  (c) a single record object:       {"id": ..., "rules": ...}
                _list = next((v for v in data.values() if isinstance(v, list)), None)
                if _list is not None:
                    data = _list
                elif data and all(isinstance(v, dict) for v in data.values()):
                    data = [{**v, "id": k} for k, v in data.items()]   # (b)
                elif "id" in data or "rules" in data:
                    data = [data]                                       # (c)
                else:
                    data = []
            if not isinstance(data, list):
                try:
                    import diag_log as _dl
                    _dl.log_warn("regression.cp_ai_chunk",
                                 f"reply not a JSON list for {len(chunk_ids)} ids — "
                                 f"discarded, fell back to heuristic")
                except Exception:
                    pass
                return
            wanted = set(chunk_ids)
            seen, scored = set(), {}
            for rec in data:
                if not isinstance(rec, dict):
                    continue
                sid = _sid(rec.get("id"))
                if sid not in wanted or sid in seen:
                    continue   # hallucinated/duplicate id — ignore rather than trust
                seen.add(sid)
                score = _cp_facet_score(rec)
                crit_words = len((texts[sid].get("crit") or "").split())
                desc_words = len((texts[sid].get("desc") or "").split())
                # Guard 1 (existing): substantial AC text but an all-zero facet
                # count reads as a lazy/empty answer, not a genuinely trivial
                # story — distrust it, fall back to heuristic for this id.
                if score <= 0 and crit_words > 50:
                    continue
                # Guard 2 (symmetric content bound): a near-empty story has no
                # testable facets to count, so a POSITIVE score is a
                # hallucination — not signal. Ignore it and let the heuristic
                # (which correctly floors an empty story) govern. Without this a
                # blank "Test Story" out-scored a fully-specified one and took
                # the MAX estimate while the rich story took the min (observed
                # live on a weak model: empty → 8 h, rich → 1 h). Clean
                # principle: the AI may only refine complexity WITHIN what the
                # content evidences; it never manufactures complexity the text
                # doesn't contain.
                if score > 0 and (crit_words + desc_words) < 8:
                    continue
                scored[sid] = score
            # Most of the chunk failing validation suggests the whole reply
            # was unreliable — discard the chunk entirely rather than trust
            # a couple of survivors that might just be coincidental. Measure
            # against the CONTENTFUL stories only: a near-empty story is skipped
            # by design (guard 2 above), so counting it as a failure would wrongly
            # discard a perfectly good reply on any small sprint that happens to
            # contain a blank story.
            contentful = sum(
                1 for s in chunk_ids
                if (len((texts[s].get("crit") or "").split())
                    + len((texts[s].get("desc") or "").split())) >= 8)
            need = max(1, contentful * 0.7) if contentful else 1
            if len(scored) < need:
                try:
                    import diag_log as _dl
                    _dl.log_warn("regression.cp_ai_chunk",
                                 f"unreliable reply: scored {len(scored)} of "
                                 f"{len(chunk_ids)} ids (needed ≥{need:.0f}) — chunk "
                                 f"discarded, fell back to heuristic")
                except Exception:
                    pass
                return
            with lock:
                out.update(scored)
        except Exception as _ce:
            try:
                import diag_log as _dl
                _dl.log("regression.cp_ai_chunk", _ce)
            except Exception:
                pass
            return   # this chunk's ids simply fall back to the heuristic

    import concurrent.futures as _cf
    _done = {"n": 0}
    _total = len(ids)

    def _do_chunk_tracked(chunk_ids):
        _do_chunk(chunk_ids)
        if progress:
            with lock:
                _done["n"] += len(chunk_ids)
                n = min(_done["n"], _total)
            try:
                progress(n, _total)
            except Exception:
                pass
    if progress:
        try:
            progress(0, _total)
        except Exception:
            pass
    with _cf.ThreadPoolExecutor(max_workers=_cp_ai_workers()) as ex:
        list(ex.map(_do_chunk_tracked, chunks))
    # Recovery pass: weak models sometimes OMIT a few ids from the list even
    # with ample tokens. Re-request the CONTENTFUL ids that came back unscored
    # (a near-empty story is excluded by the content guard on purpose, so a
    # retry there would only invite a hallucinated score). One extra pass.
    def _contentful(_sid_):
        _t = texts.get(_sid_, {}) or {}
        return (len((_t.get("crit") or "").split())
                + len((_t.get("desc") or "").split())) >= 8
    _retry = [i for i in ids if i not in out and _contentful(i)]
    if _retry:
        _rchunks = [_retry[k:k + _CP_CHUNK_SIZE]
                    for k in range(0, len(_retry), _CP_CHUNK_SIZE)]
        with _cf.ThreadPoolExecutor(max_workers=_cp_ai_workers()) as ex2:
            list(ex2.map(_do_chunk, _rchunks))
    _missing = [i for i in ids if i not in out]
    if _missing:
        try:
            import diag_log as _dl
            _dl.log_warn("regression.cp_ai_complexity",
                         f"{len(_missing)} of {len(ids)} stories fell back to the "
                         f"heuristic (no AI score): {_missing}")
        except Exception:
            pass
    return out


def _cp_blend_complexity(units, ai_scores):
    """Combine the word-count heuristic with the AI facet score, 70% AI /
    30% heuristic where an AI score exists, heuristic-only otherwise. Both
    signals are normalized to [0,1] ACROSS THIS SPRINT'S STORIES first —
    the heuristic is unbounded word count and the AI score is a small
    bounded sum, so blending raw values would just let whichever signal has
    the bigger numbers dominate. Returns a new {id: blended_units} dict on
    the same rough scale _cp_estimate_and_assign already expects (its own
    min/max mapping renormalizes again across the priority-boosted score,
    so this only needs to get the RELATIVE ordering right, not any
    particular absolute scale)."""
    if not units:
        return units
    ids = list(units.keys())
    u_vals = [units[i] for i in ids]
    u_lo, u_hi = min(u_vals), max(u_vals)
    u_span = (u_hi - u_lo) or 1.0

    ai_ids = [i for i in ids if i in ai_scores]
    if ai_ids:
        a_vals = [ai_scores[i] for i in ai_ids]
        a_lo, a_hi = min(a_vals), max(a_vals)
        a_span = (a_hi - a_lo) or 1.0
    else:
        a_lo = a_span = 1.0

    out = {}
    for i in ids:
        u_norm = (units[i] - u_lo) / u_span
        if i in ai_scores:
            a_norm = (ai_scores[i] - a_lo) / a_span
            out[i] = 0.7 * a_norm + 0.3 * u_norm
        else:
            out[i] = u_norm
    return out


def _loading_field(text):
    """A bordered field that shows a small spinner + message — used while plans /
    stories are being fetched in the background."""
    return ft.Container(
        ft.Row([ft.ProgressRing(width=16, height=16, stroke_width=2, color=T.VIOLET),
                ft.Text(text, size=13, color=T.INK_3, expand=True)],
               spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(vertical=12, horizontal=12),
        bgcolor=T.CARD, border=ft.Border.all(1, T.BORDER), border_radius=T.R)


def _discover_suite_map(app, plan_id, story_ids):
    """One HTTP call per plan → {story_id: suite_id}. Result cached."""
    story_ids = set(story_ids)
    cache = getattr(app, "_reg_suite_cache", {})
    if plan_id in cache:
        return cache[plan_id]
    # NOT reads_stories_from_azure(): that asks where the STORIES live, and on a
    # hybrid Azure is the read side for stories/acceptance-criteria ONLY. Test
    # CASES — and the suites holding them — live in the WRITE target (TestRail),
    # so a hybrid must resolve suites there. Only the pure-Azure backend uses the
    # Azure suite endpoint below.
    if not backend_setup.is_azure(getattr(app, "creds", {}) or {}):
        smap = backend_setup.suite_map_for_stories(app, plan_id, story_ids)
        try:
            app._reg_suite_cache[plan_id] = smap
        except Exception:
            pass
        return smap
    url = (f"https://dev.azure.com/{E.AZURE_ORG}/{app.project}"
           f"/_apis/testplan/Plans/{plan_id}/Suites?api-version=7.0&$expand=true")
    try:
        data = E._azure_get(url)
    except Exception:
        return {}
    smap = {}
    for suite in data.get("value", []):
        sid = suite.get("id")
        req_id = suite.get("requirementId")
        # story_ids is a set of canonical string ids (see _sid); the Azure suite
        # carries a numeric requirementId / "<id>: name" — match in string form.
        if req_id and _sid(req_id) in story_ids:
            smap[_sid(req_id)] = sid
            continue
        name = suite.get("name", "")
        try:
            cand = _sid(name.split(":")[0].strip())
            if cand in story_ids:
                smap[cand] = sid
        except (ValueError, IndexError):
            pass
    try:
        app._reg_suite_cache[plan_id] = smap
    except Exception:
        pass
    return smap


def _count_cases(app, selected, progress=None):
    """Test cases per story. Backends that track test-to-story links (Jira +
    Zephyr's Coverage) count EVERY linked test first — tests written outside
    QA Studio don't live in its "KEY Title" folders, so folder counting alone
    found 15 cases for 266 stories. Stories still at 0 then get the folder
    count as a fallback."""
    def _report(done, total, phase):
        if progress:
            try:
                progress(done, total, phase)
            except TypeError:
                progress(done, total)      # older 2-arg callbacks
            except Exception:
                pass
    linked = _count_linked_cases(app, selected, _report)
    if linked is None:
        return _count_folder_cases(app, selected, progress)
    rest = [s for s in selected if not linked.get(_sid(s["id"]))]
    if rest:
        folder = _count_folder_cases(app, rest, progress)
        for sid, n in folder.items():
            linked[sid] = max(linked.get(sid, 0), n)
    return linked


def _count_linked_cases(app, selected, report):
    """{story_id: linked test count} via the backend's link lookup (parallel,
    cached per story), or None when the backend has no such lookup (Azure,
    TestRail hybrids) — those keep the suite/folder count."""
    import concurrent.futures as _cf
    creds = getattr(app, "creds", {}) or {}
    if backend_setup.is_azure(creds):
        return None
    try:
        backend = backend_setup.get_backend(app)
    except Exception:
        return None
    fn = getattr(backend, "linked_test_case_count", None)
    if not callable(fn):
        return None
    cache = getattr(app, "_reg_case_count_cache", None)
    if cache is None:
        cache = app._reg_case_count_cache = {}
    counts, todo = {}, []
    for s in selected:
        sid = _sid(s["id"])
        if ("linked:" + sid) in cache:
            counts[sid] = cache["linked:" + sid]
        else:
            todo.append(sid)

    def _one(sid):
        try:
            return sid, int(fn(sid) or 0)
        except Exception:
            return sid, 0
    total, done = len(todo), 0
    report(0, total, "linked")
    if todo:
        with _cf.ThreadPoolExecutor(max_workers=min(12, total)) as ex:
            for _f in _cf.as_completed([ex.submit(_one, sid) for sid in todo]):
                sid, n = _f.result()
                counts[sid] = n
                cache["linked:" + sid] = n
                done += 1
                if done % 5 == 0 or done == total:
                    report(done, total, "linked")
                if done % 8 == 0:
                    _time.sleep(0.01)
    return counts


def _cases_txt(r):
    """'~5' for an estimated count, '5' for a counted one (text exports + UI)."""
    return ("~%d" % r["cases"]) if r.get("cases_est") else str(r["cases"])


def _estimate_cases(app, story_ids):
    """{story_id: estimated case count} from story size, for stories with no
    test cases at all (see EST_* above). Uses Sprint Plan's content units."""
    if not story_ids:
        return {}
    try:
        units, _texts = _fetch_cp_complexity(app, list(story_ids))
    except Exception:
        units = {}
    out = {}
    for sid in story_ids:
        u = float(units.get(_sid(sid), 1.0) or 1.0)
        out[_sid(sid)] = int(max(EST_MIN_CASES,
                                 min(EST_MAX_CASES, round(u / EST_UNITS_PER_CASE))))
    return out


def _count_folder_cases(app, selected, progress=None):
    """Phase 1: suite map per plan (1 call/plan, parallel, cached).
    Phase 2: test case count per suite (parallel, up to 16 workers).

    progress(done, total) — optional callback invoked as suites are counted, so the
    UI can show live progress instead of a blank 'Generating…'."""
    import concurrent.futures as _cf
    counts = {_sid(s["id"]): 0 for s in selected}
    by_plan = {}
    for s in selected:
        by_plan.setdefault(s.get("plan_id"), []).append(_sid(s["id"]))

    def _report(done, total, phase):
        # phase "find" = locating each story's suite/folder, "count" = counting
        # the cases in them; the UI shows both on one bar.
        if progress:
            try:
                progress(done, total, phase)
            except TypeError:
                progress(done, total)      # older 2-arg callbacks
            except Exception:
                pass

    tasks = []
    plan_items = [(pid, sids) for pid, sids in by_plan.items() if pid]
    _report(0, len(selected), "find")
    with _cf.ThreadPoolExecutor(max_workers=min(8, len(plan_items) or 1)) as ex:
        futs = {ex.submit(_discover_suite_map, app, pid, sids): (pid, sids)
                for pid, sids in plan_items}
        for fut, (pid, sids) in futs.items():
            smap = fut.result()
            for sid in sids:
                suite_id = smap.get(sid)
                if suite_id:
                    tasks.append((sid, pid, suite_id))
    _report(len(selected), len(selected), "find")

    # Per-suite count cache: a suite's case count doesn't change between
    # generates in a session, so re-generating (or tweaking resources and
    # re-running) costs ZERO network for suites we've already counted. This is
    # the single biggest lever — the first count of 433 suites took ~92 s.
    cache = getattr(app, "_reg_case_count_cache", None)
    if cache is None:
        cache = {}
        app._reg_case_count_cache = cache

    todo = []
    for sid, pid, suite_id in tasks:
        if suite_id in cache:
            counts[sid] = cache[suite_id]
        else:
            todo.append((sid, pid, suite_id))

    def _one(t):
        sid, pid, suite_id = t
        # Routed: Azure counts its own suite, a hybrid counts the TestRail
        # section that actually holds the cases (see suite_map_for_stories).
        n = backend_setup.count_cases_in_suite(app, pid, suite_id)
        return sid, suite_id, n

    if todo:
        # 16 workers: 24 measured SLOWER (Azure rate-limits) and starved the UI
        # thread's GIL share, which is what made renders freeze during a parallel
        # generate. Fewer concurrent JSON parses = a more responsive UI.
        _total, _done = len(todo), 0
        _report(0, _total, "count")
        with _cf.ThreadPoolExecutor(max_workers=min(16, _total)) as ex:
            _futs = [ex.submit(_one, t) for t in todo]
            for _f in _cf.as_completed(_futs):    # as-completed -> accurate progress
                sid, suite_id, n = _f.result()
                counts[sid] = n
                cache[suite_id] = n
                _done += 1
                if _done % 5 == 0 or _done == _total:
                    _report(_done, _total, "count")
                if _done % 8 == 0:
                    _time.sleep(0.01)             # yield GIL so the UI stays responsive
    return counts


def build_rows(app, selected, progress=None):
    _cache_load(app)   # warm caches from disk on the first generate of a session
    ids = [_sid(s["id"]) for s in selected]
    # meta (System.Parent/priority/state) and per-suite test-case counting are
    # independent Azure fetches -- run them CONCURRENTLY so Generate waits
    # max(meta, counts) instead of their sum.
    _brc = {}
    def _brc_counts():
        try:
            if getattr(app, "_reg_effort_mode", True):
                with _perf(f"build_rows.count_cases ({len(selected)} stories)"):
                    _brc["counts"] = _count_cases(app, selected, progress=progress)
            else:
                _brc["counts"] = {_sid(s["id"]): 0 for s in selected}
        except Exception:
            _brc["counts"] = {_sid(s["id"]): 0 for s in selected}
    import threading as _th_br
    _brc_t = _th_br.Thread(target=_brc_counts, daemon=True)
    _brc_t.start()
    with _perf(f"build_rows.fetch_meta ({len(ids)} stories)"):
        meta = _fetch_meta(app, ids)
    _brc_t.join()
    counts = _brc.get("counts", {}) or {}
    # Fair estimate: a story with NO test cases still needs regression time —
    # estimate its case count from its size instead of counting it as 0 h.
    estimated = {}
    if getattr(app, "_reg_effort_mode", True):
        _zero = [_sid(s["id"]) for s in selected if not counts.get(_sid(s["id"]))]
        if _zero:
            if progress:
                try:
                    progress(0, len(_zero), "estimate")
                except Exception:
                    pass
            with _perf(f"build_rows.estimate_cases ({len(_zero)} stories)"):
                estimated = _estimate_cases(app, _zero)
    _cache_save(app)   # persist freshly-fetched counts/meta/features for next launch
    story_features = getattr(app, "_reg_story_features", {})
    feat_cache = getattr(app, "_reg_feature_name_cache", {}) or {}
    # Each story's parent work item IS its Feature. _fetch_meta already pulled
    # System.Parent (free), so the feature id is known with no extra request. The
    # feature NAME is read from cache only here — resolving uncached names is done
    # OFF the generate path (background, below) so a cold cache can never block the
    # UI / freeze the nav while the heavy test-case counting is running.
    parent_of = {}
    for s in selected:
        sid = _sid(s["id"])
        p = meta.get(sid, {}).get("parent_id")
        if p:
            parent_of[sid] = _sid(p)
    rows = []
    for s in selected:
        sid = _sid(s["id"])
        m = meta.get(sid, {})
        pri = m.get("priority", DEFAULT_PRIORITY)
        real = counts.get(sid, 0)
        is_est = (not real) and sid in estimated
        cases = estimated[sid] if is_est else real
        boost = PRIORITY_BOOST.get(pri, 1.0)
        hours = round(cases * (AVG_MINUTES_PER_CASE / 60.0) * boost, 2)
        _pfeat = parent_of.get(sid)
        fid = (s.get("feature_id") or story_features.get(sid, (None, ""))[0] or _pfeat)
        fname = (s.get("feature_name") or story_features.get(sid, (None, ""))[1]
                 or (feat_cache.get(_pfeat) if _pfeat else "") or "")
        rows.append({"id": sid, "title": m.get("title", "") or s.get("title", ""),
                     "state": m.get("state", "Unknown"), "priority": pri,
                     "cases": cases, "cases_est": is_est, "cases_real": real,
                     "boost": boost, "hours": hours,
                     "plan_id": s.get("plan_id"), "assignee": "",
                     "feature_id": fid, "feature_name": fname})
    # Feature ids come from meta (free); names normally come from the cache that
    # _reload_plan_stories warmed during story load (fast path -> the loop below is
    # a no-op). Fallback: if that pre-warm didn't apply to THIS selection — after
    # Regenerate / Clear caches (which drop the feature caches), or a selection that
    # didn't reload stories — resolve the still-missing names here so the plan still
    # groups by feature. No network happens when the cache is already warm.
    _missing = sorted({r["feature_id"] for r in rows
                       if r.get("feature_id") and not r.get("feature_name")})
    if _missing:
        try:
            _names = _fetch_feature_names(app, _missing)
            for _r in rows:
                if not _r.get("feature_name"):
                    _r["feature_name"] = _names.get(_r.get("feature_id"), "")
        except Exception:
            pass
    return rows


def assign_resources(rows, names):
    """Greedy balance: largest story → least-loaded resource. Sets r['assignee'].
    Returns {name: total_hours}.

    Stories with no test cases have 0 estimated hours; balancing on hours alone
    dumps all of them onto whichever resource is least-loaded (it stays least-
    loaded after a 0-hour add). So zero-effort stories are instead spread by head-
    count, and hour-ties are broken by head-count too, keeping the split even."""
    if not names:
        for r in rows:
            r["assignee"] = ""
        return {}
    load = {n: 0.0 for n in names}
    cnt = {n: 0 for n in names}
    for r in sorted(rows, key=lambda x: -x["hours"]):
        if r["hours"] > 0:
            n = min(names, key=lambda k: (load[k], cnt[k]))   # by effort, then count
        else:
            n = min(names, key=lambda k: cnt[k])              # no cases -> even by count
        r["assignee"] = n
        load[n] = round(load[n] + r["hours"], 2)
        cnt[n] += 1
    return load


def plan_payload(app):
    if getattr(app, "_reg_mode", "existing") == "create":
        return _cp_payload(app)
    rows = [dict(r) for r in (app._reg_selected_rows or [])]
    names = list(app._reg_res_names or [])
    load = assign_resources(rows, names)
    count = app._reg_res_count or len(names) or 1
    total_cases = sum(r["cases"] for r in rows)
    est_cases = sum(r["cases"] for r in rows if r.get("cases_est"))
    est_stories = sum(1 for r in rows if r.get("cases_est"))
    total_hours = round(sum(r["hours"] for r in rows), 2)
    per_person = round(total_hours / count, 2) if count else total_hours
    # Section 3 toggle: when effort mode is off, hours are always 0 (build_rows
    # skipped case-counting), so "days" would be a meaningless 0.0 for every
    # story — leave both at 0 rather than implying a real (empty) estimate.
    effort_on = getattr(app, "_reg_effort_mode", True)
    total_days = round(total_hours / WORK_DAY_HOURS, 2) if effort_on else 0.0
    per_person_days = round(per_person / WORK_DAY_HOURS, 2) if effort_on else 0.0
    workload = []
    if names:
        cnt = {n: 0 for n in names}
        ccases = {n: 0 for n in names}
        for r in rows:
            a = r.get("assignee")
            if a in cnt:
                cnt[a] += 1
                ccases[a] += r["cases"]
        workload = [{"name": n, "stories": cnt[n], "cases": ccases[n],
                     "hours": round(load.get(n, 0.0), 2),
                     "days": (round(load.get(n, 0.0) / WORK_DAY_HOURS, 2)
                              if effort_on else 0.0)} for n in names]
    plans = list(app._reg_plans_selected or [])
    # Show only the sprint number ("Sprint 22") in exports/email instead of the
    # full ADO test-plan name ("<Project>_Sprint 22"). Fall back to the full name
    # if a plan has no recognizable sprint number. Multiple sprints compress to
    # a range ("Sprint 1 to Sprint 4") via _sprint_range_label() instead of
    # listing every one out.
    plan_names = _sprint_range_label(
        [_sprint_num(p.get("name", "")) or p.get("name", "") for p in plans]
    ) or (_sprint_num(getattr(app, "plan_name", "") or "")
          or (getattr(app, "plan_name", "") or ""))
    plan_ids = ", ".join(str(p["id"]) for p in plans)
    return {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "project": app.project, "plan_id": plan_ids,
            "plan_name": plan_names, "plans": plans,
            "report_title": "Regression Test Plan", "mode": "existing",
            "avg_minutes_per_case": AVG_MINUTES_PER_CASE,
            "priority_boost": PRIORITY_BOOST, "resources_count": count,
            "resource_names": names, "stories": rows, "workload": workload,
            "total_stories": len(rows), "total_cases": total_cases,
            "est_cases": est_cases, "est_stories": est_stories,
            "total_hours": total_hours, "hours_per_person": per_person,
            "effort_mode": effort_on,
            "total_days": total_days, "hours_per_person_days": per_person_days,
            # Backend labels captured HERE, where `app` is available — the
            # exporters and the email builder receive only this dict, so without
            # them every deliverable hardcoded "Azure DevOps" regardless of the
            # active backend. Two different labels on purpose: test cases come
            # from the case store (TestRail on a hybrid) while priority/story
            # links come from the story source (Azure or Jira).
            "case_store": backend_setup.case_store_label(app),
            "story_store": backend_setup.story_store_label(app),
            # Per-story links, resolved through the backend seam rather than
            # _wi_url's hardcoded dev.azure.com (wrong on any Jira-sourced
            # backend). Keyed by story id; exporters fall back to _wi_url.
            "story_urls": {str(r["id"]): (backend_setup.item_url(app, r["id"]) or "")
                           for r in rows if r.get("id") is not None}}


# ═══════════════════════════════════════════════════════════════════════════════
#  EXPORTERS
# ═══════════════════════════════════════════════════════════════════════════════
# ── email visual helpers ───────────────────────────────────────────────────────
_AV_COLORS = ["#3A57D6", "#1F9D57", "#6A52F0", "#1C80E0", "#C2860C", "#6A33A8"]

def _av(name):
    """Return (initial, color) for an assignee avatar."""
    nm = (name or "").strip()
    if not nm:
        return "—", "#9FA2B2"
    return nm[0].upper(), _AV_COLORS[sum(ord(c) for c in nm) % len(_AV_COLORS)]

def _email_pri(p):
    """Return (bg, fg, label) for a priority chip in the email."""
    return {1: ("#FCEBEC", "#E0474D"), 2: ("#FAF1DD", "#C2860C"),
            4: ("#E5F6EC", "#1F9D57")}.get(p, ("#F4F6FB", "#6E7180")) + (f"P{p}",)


def _wi_url(project, sid, d=None):
    """Story link for exports (xlsx/docx/pdf/json) and the email.

    Prefers the URL resolved through the backend seam at plan-build time
    (`d["story_urls"]`), because this function's own fallback hardcodes
    dev.azure.com — correct for Azure and the Azure→TestRail hybrid (whose
    stories ARE Azure work items), but wrong on any Jira-sourced backend.
    Falls back to the Azure form when no resolved URL is available, so older
    callers/plan dicts keep working unchanged."""
    if d:
        hit = (d.get("story_urls") or {}).get(str(sid))
        if hit:
            return hit
    from urllib.parse import quote
    try:
        org = E.AZURE_ORG or ""
    except Exception:
        org = ""
    return (f"https://dev.azure.com/{quote(str(org), safe='')}/"
            f"{quote(str(project or ''), safe='')}/_workitems/edit/{sid}")


def _plan_html(d):
    """Polished, Outlook-safe HTML summary of the plan for the email body.

    Table-based with inline styles so it renders across Outlook / Gmail / Apple
    Mail. Shares the same masthead/hero/metric-strip/section-head/footer design
    language and palette as engine.py's build_report_email / build_sprint_summary_email
    (the app's actual cyan/teal accent — see theme.py's VIOLET/VIOLET_INK/VIOLET_SOFT),
    so all three report emails read as one consistent brand. The external-sender
    warning some inboxes show is injected by the mail server, not here.

    Every free-text field below (story/feature title, assignee name, plan
    name) is passed through html.escape() before being dropped into this
    f-string HTML — those come from Azure DevOps work items or resource
    names, which anyone with edit access to the project could set to
    anything, including literal HTML/script markup, not from a fixed set
    this app controls. Same convention engine.py's own report emails already
    use throughout (build_report_email, build_sprint_summary_email,
    build_ai_usage_email).
    """
    import html as _html
    PAPER="#E9E8EE"; CARD="#FFFFFF"; TINT="#FAFAFC"
    INK="#1B1A22"; INK2="#6B6975"; INK3="#9C9AA6"
    LINE="#E8E7EE"; LINE2="#F1F0F5"
    VIOLET="#0E9CC0"; VIOLET_INK="#0B6E86"; VIOLET_SOFT="#D6F4FB"
    GREEN="#1F8A52"; GREEN_SOFT="#E7F4ED"
    UI='"Segoe UI",Roboto,Helvetica,Arial,sans-serif'
    MONO='"SFMono-Regular",Consolas,Menlo,monospace'

    def _sec_head(dot, title, count):
        return (f"<table role='presentation' cellpadding='0' cellspacing='0'><tr>"
                f"<td valign='middle' style='padding-right:10px'><span style='display:inline-block;"
                f"width:9px;height:9px;border-radius:50%;background:{dot}'></span></td>"
                f"<td valign='middle' style='font-size:14.5px;font-weight:700;color:{INK};"
                f"letter-spacing:-.2px'>{title}</td>"
                f"<td valign='middle' style='padding-left:9px'><span style='font-family:{MONO};"
                f"font-size:11px;font-weight:700;color:{INK2};background:{LINE2};border-radius:20px;"
                f"padding:3px 9px'>{count}</span></td></tr></table>")

    # Sprint Plan estimates from an hours range (no existing test cases), so the
    # test-case metric is hidden whenever the plan has zero cases.
    show_cases = (d.get("total_cases") or 0) > 0
    # Regression Plan's Section 3 toggle can skip effort entirely; Sprint Plan
    # always has it on (see _cp_payload). Off: a dash reads clearer than a
    # misleading "0h". On: days ride along as a small caption under the hours
    # — same "label over value, sub under value" idiom as the in-app KPI tiles
    # (_kpi_tile's sub= param), instead of cramming "12.3h · 1.5d" onto one line.
    effort_on = d.get("effort_mode", True)
    metrics_data = [(strings.t("reg_stories"), d["total_stories"], INK, None)]
    if show_cases:
        metrics_data.append(("Test cases", d["total_cases"], INK, None))
    if effort_on:
        metrics_data.append(("Total effort", f"{d['total_hours']}h", VIOLET_INK,
                            f"&#8776; {d.get('total_days', 0)}&nbsp;workdays"))
        metrics_data.append(("Per person", f"{d['hours_per_person']}h", GREEN,
                            f"&#8776; {d.get('hours_per_person_days', 0)}&nbsp;workdays"))
    else:
        metrics_data.append(("Total effort", "—", VIOLET_INK, None))
        metrics_data.append(("Per person", "—", GREEN, None))
    mcells = ""
    for i, (k, v, col, sub) in enumerate(metrics_data):
        bl = "" if i == 0 else f"border-left:1px solid {LINE2};"
        sub_html = (f"<div style='font-size:10px;font-weight:600;color:{INK3};"
                   f"margin-top:4px'>{sub}</div>" if sub else "")
        mcells += (f"<td width='1' style='{bl}padding:13px 6px 14px;text-align:center;vertical-align:top'>"
                   f"<div style='font-size:9.5px;font-weight:700;letter-spacing:1px;color:{INK3};"
                   f"text-transform:uppercase'>{k}</div>"
                   f"<div style='font-family:{MONO};font-size:22px;font-weight:700;color:{col};"
                   f"margin-top:6px;line-height:1'>{v}</div>{sub_html}</td>")
    kpis = (f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            f"style='border:1px solid {LINE};border-radius:12px;table-layout:fixed'>"
            f"<tr>{mcells}</tr></table>")

    # story rows
    def _story_html_row(r):
        bg, fg, lab = _email_pri(r["priority"])
        init, acol = _av(r.get("assignee", ""))
        who = _html.escape((r.get("assignee") or "").strip())
        asg = (
            f"<table role='presentation' cellpadding='0' cellspacing='0'><tr>"
            f"<td width='24' style='vertical-align:middle'>"
            f"<div style='width:24px;height:24px;line-height:24px;border-radius:50%;"
            f"background:{acol};color:#fff;text-align:center;font-size:10px;font-weight:700;"
            f"font-family:Segoe UI,Arial,sans-serif'>{_html.escape(str(init))}</div></td>"
            f"<td style='padding-left:9px;font-size:13px;font-weight:600;color:{INK2};"
            f"white-space:nowrap;vertical-align:middle'>{who or '—'}</td></tr></table>")
        cases_cell = (
            f"<td style='padding:12px 8px;text-align:right;font-family:{MONO};"
            f"font-size:13.5px;color:{INK2}'>{r['cases']}</td>") if show_cases else ""
        return (
            f"<tr style='border-top:1px solid {LINE2}'>"
            f"<td style='padding:12px 14px;font-family:{MONO};font-size:13px;"
            f"font-weight:600;white-space:nowrap'>"
            f"<a href='{_wi_url(d['project'], r['id'], d)}' "
            f"style='color:{VIOLET_INK};text-decoration:none'>{r['id']}</a></td>"
            f"<td style='padding:12px 8px;font-size:13.5px;font-weight:600;color:{INK}'>"
            f"{_html.escape(r['title']) if r['title'] else '—'}</td>"
            f"<td style='padding:12px 8px;text-align:center'>"
            f"<span style='font-family:{MONO};font-size:11px;font-weight:700;"
            f"padding:3px 8px;border-radius:6px;background:{bg};color:{fg}'>{lab}</span></td>"
            + cases_cell +
            f"<td style='padding:12px 8px;text-align:right;font-family:{MONO};"
            f"font-size:13.5px;font-weight:700;color:{INK}'>{r['hours']}</td>"
            f"<td style='padding:12px 14px'>{asg}</td></tr>")

    from collections import OrderedDict as _ODh
    _feat_grps_h = _ODh()
    for r in d["stories"]:
        _feat_grps_h.setdefault(
            (r.get("feature_id"), r.get("feature_name") or "No Feature"), []).append(r)
    _html_ncols = 4 + (1 if show_cases else 0)  # id + title + pri + [cases] + hours + asg
    # Capped like every other email report's row list (build_report_email's
    # per_story/skipped_items, build_sprint_summary_email's stories,
    # build_ai_usage_email's rows) — a big regression/sprint plan can run into
    # hundreds of stories, and listing every one makes the email huge and
    # unreadable on a phone. The in-app Regression Plan screen is still the
    # full source of truth. Stops mid-feature-group once the cap is hit so a
    # feature header is never shown with zero stories under it.
    _STORY_CAP_H = 150
    srows = []
    _shown_h = 0
    for (_fid_h, _fname_h), _fstories_h in _feat_grps_h.items():
        if _shown_h >= _STORY_CAP_H:
            break
        _fid_label_h = f"[{_html.escape(str(_fid_h))}]  " if _fid_h else ""
        srows.append(
            f"<tr style='background:{VIOLET_SOFT};border-top:2px solid {VIOLET}'>"
            f"<td colspan='{_html_ncols + 2}' style='padding:7px 14px;font-size:10.5px;"
            f"font-weight:700;color:{VIOLET_INK};letter-spacing:.4px;"
            f"text-transform:uppercase'>"
            f"Feature: {_fid_label_h}{_html.escape(str(_fname_h))}</td></tr>")
        for r in _fstories_h:
            if _shown_h >= _STORY_CAP_H:
                break
            srows.append(_story_html_row(r))
            _shown_h += 1
    _cols = [("Story", "14px", ""), ("Title", "8px", ""),
             ("Pri", "8px", "text-align:center")]
    if show_cases:
        _cols.append(("Cases", "8px", "text-align:right"))
    _cols += [("Hours", "8px", "text-align:right"), ("Assignee", "14px", "")]
    story_tbl = (
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        f"style='border:1px solid {LINE};border-radius:12px;min-width:520px'>"
        f"<tr style='background:{TINT}'>"
        + "".join(f"<td style='padding:10px {p};font-size:10.5px;letter-spacing:.5px;"
                  f"text-transform:uppercase;color:{INK3};font-weight:700;{a}'>{h}</td>"
                  for h, p, a in _cols)
        + "</tr>" + "".join(srows) + "</table>")
    _plan_stories_more_h = (
        f"<div style='margin-top:8px;font-size:11px;color:{INK3}'>&hellip; and "
        f"{len(d['stories']) - _shown_h} more &middot; see the attached document for the "
        f"full list</div>") if len(d["stories"]) > _shown_h else ""

    # workload bars
    wl_block = ""
    wl = d.get("workload", [])
    if wl:
        maxw = max((w["hours"] for w in wl), default=0) or 1
        max_cnt = max((w["stories"] for w in wl), default=0) or 1
        wrows = []
        for w in wl:
            init, acol = _av(w["name"])
            # Bar visualizes hours share when effort's on, story-count share
            # when it's off — same switch the in-app workload cards make.
            pct = max(4, int(round((
                (w["hours"] / maxw) if effort_on else (w["stories"] / max_cnt)
            ) * 100)))
            if effort_on:
                hrs_html = (
                    f"<span style='font-family:{MONO};font-size:14px;font-weight:700;"
                    f"color:{INK};padding-left:8px'>{w['hours']} h</span>"
                    f"<span style='font-family:{MONO};font-size:10.5px;font-weight:600;"
                    f"color:{INK3};padding-left:5px'>&middot; {w.get('days', 0)}d</span>")
            else:
                hrs_html = (f"<span style='font-family:{MONO};font-size:14px;"
                           f"font-weight:700;color:{INK3};padding-left:8px'>&mdash;</span>")
            wrows.append(
                f"<tr><td width='118' style='padding:7px 0'>"
                f"<table role='presentation' cellpadding='0' cellspacing='0'><tr>"
                f"<td width='22' style='vertical-align:middle'>"
                f"<div style='width:22px;height:22px;line-height:22px;border-radius:6px;"
                f"background:{acol};color:#fff;text-align:center;font-size:10px;"
                f"font-weight:700;font-family:Segoe UI,Arial,sans-serif'>{_html.escape(str(init))}</div></td>"
                f"<td style='padding-left:9px;font-size:13px;font-weight:700;color:{INK};"
                f"vertical-align:middle'>"
                f"{_html.escape(str(w['name']))}</td></tr></table></td>"
                f"<td style='padding:7px 14px'>"
                f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
                f"style='background:{LINE2};border-radius:99px'><tr>"
                f"<td height='8' style='background:{acol};border-radius:99px;width:{pct}%;"
                f"font-size:0;line-height:0'>&nbsp;</td>"
                f"<td style='font-size:0;line-height:0'>&nbsp;</td></tr></table></td>"
                f"<td width='150' align='right' style='padding:7px 0;white-space:nowrap'>"
                f"<span style='font-size:11.5px;color:{INK3}'>{w['stories']} stories</span>"
                + hrs_html + "</td></tr>")
        _wl_pill = (f"&#8776; {d['hours_per_person']} h &middot; "
                   f"{d.get('hours_per_person_days', 0)}d / person" if effort_on
                   else "Split evenly by story count")
        wl_block = (
            f"<tr><td style='padding:26px 32px;border-top:1px solid {LINE}'>"
            f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'><tr>"
            f"<td>{_sec_head(GREEN, 'Resource workload', len(wl))}</td>"
            f"<td align='right'><span style='font-size:11.5px;font-weight:700;color:{GREEN};"
            f"background:{GREEN_SOFT};padding:5px 11px;border-radius:999px'>"
            f"{_wl_pill}</span></td></tr></table>"
            f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            f"style='margin-top:14px'>" + "".join(wrows) + "</table></td></tr>")

    scope = _html.escape(str(d["plan_name"] or d["project"]))
    kind = _html.escape(str(d.get("report_title", "Regression Test Plan")))

    # masthead — same layout as the run report / sprint summary emails
    masthead = (
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'><tr>"
        f"<td width='34' valign='middle' style='padding-right:13px'>{E._logo_tag(34)}</td>"
        f"<td valign='middle'>"
        f"<div style='font-size:15px;font-weight:700;color:{INK};letter-spacing:-.2px'>QA Studio</div>"
        f"<div style='font-size:12px;font-weight:700;color:{VIOLET_INK};margin-top:2px'>{kind} &middot; Report</div>"
        f"</td>"
        f"<td valign='middle' align='right' style='font-family:{MONO};font-size:11px;"
        f"color:{INK3};font-weight:700'>{d['generated']}</td></tr></table>")

    # hero — pill + headline + subtitle, same treatment as the other two reports
    hero = (
        f"<span style='display:inline-block;background:{VIOLET_SOFT};color:{VIOLET_INK};"
        f"font-size:11px;font-weight:700;letter-spacing:.4px;padding:5px 12px;"
        f"border-radius:20px'>PLAN SUMMARY</span>"
        f"<div style='font-size:23px;font-weight:700;letter-spacing:-.5px;color:{INK};"
        f"line-height:1.2;margin:14px 0 0'>{kind}</div>"
        f"<div style='font-size:13px;color:{INK2};font-weight:600;margin-top:8px'>{scope}</div>")

    footer_note = (
        f"Estimates use {d['avg_minutes_per_case']}&nbsp;min / test case weighted by "
        f"{d.get('story_store') or 'Azure DevOps'} priority." if show_cases else
        "Effort is estimated per story and balanced across the team." if effort_on else
        "Effort wasn't calculated for this plan — stories are split evenly by "
        "count across the team.")
    _src = (d.get('story_store') or E._email_source() or "") + (
        (' + ' + d['case_store']) if d.get('case_store') and d.get('case_store') != d.get('story_store') else '')
    footer = (
        E.email_footer_html(source=_src, logo=20) +
        f"<div style='font-family:{MONO};font-size:11px;color:{INK3};margin-top:8px;"
        f"line-height:1.6'>The full plan is attached as a Word document. {footer_note}</div>")

    return f"""<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
</head>
<body style='margin:0;padding:0;background:{PAPER};-webkit-text-size-adjust:100%'>
<center style='width:100%;background:{PAPER}'>
<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='background:{PAPER}'><tr>
<td align='center' style='padding:26px 12px 48px'>
<table role='presentation' width='680' cellpadding='0' cellspacing='0' style='width:680px;max-width:680px;background:{CARD};border:1px solid #DEDDE6;border-radius:16px;overflow:hidden;font-family:{UI};color:{INK}'>
  <tr><td style='height:3px;line-height:3px;font-size:0;background:{VIOLET}'>&nbsp;</td></tr>
  <tr><td style='padding:24px 32px 0'>{masthead}</td></tr>
  <tr><td style='padding:18px 32px 4px'>{hero}</td></tr>
  <tr><td style='padding:18px 32px 0'>{kpis}</td></tr>
  <tr><td style='padding:26px 32px 6px;border-top:1px solid {LINE}'>
    {_sec_head(VIOLET, 'Stories in scope', len(d.get('stories') or []))}
    <div style='margin-top:14px;overflow-x:auto;-webkit-overflow-scrolling:touch'>{story_tbl}</div>
    {_plan_stories_more_h}
    </td></tr>
  {wl_block}
  <tr><td style='padding:20px 32px 26px;border-top:1px solid {LINE};background:{TINT}'>{footer}</td></tr>
</table>
</td></tr></table></center></body></html>"""



def _out_dir():
    import platform_caps as _pc
    d = os.path.join(_pc.export_base_dir(), "QA Studio", "Regression Plans")
    os.makedirs(d, exist_ok=True)
    return d


def _stamp(app):
    if getattr(app, "_reg_mode", "existing") == "create":
        # Sprint Plan's _cp_sprint_name already goes through _sprint_range_label()
        # (see _after_sprint_change()) — nothing more to do for this branch.
        base = getattr(app, "_cp_sprint_name", "") or "sprint"
    else:
        # Was `app.plan_name` — always just the FIRST selected plan's raw name
        # (e.g. "ChambersAdmin_EServices_Sprint_1"), so a multi-sprint export's
        # filename only ever showed the first sprint even though every OTHER
        # output (email, in-app KPI strip) already compresses the full
        # selection into "Sprint 1 to Sprint 22" via _sprint_range_label().
        # Recover the shared project/team prefix from the first plan's name by
        # stripping its trailing "Sprint N" segment, then re-append the
        # compressed range so the filename matches every other output.
        _plans = app._reg_plans_selected or []
        _first_name = (_plans[0]["name"] if _plans else "") or (getattr(app, "plan_name", "") or "")
        _prefix = re.sub(r"[_\s]*[Ss]print[_\s]*\d+\s*$", "", _first_name).strip("_ ") or _first_name
        _range = _sprint_range_label([
            (_sprint_num(p.get("name") or p.get("sprint") or "") or (p.get("name") or "").strip())
            for p in _plans
        ])
        base = (f"{_prefix}_{_range}" if (_prefix and _range and _prefix != _range)
                else (_range or _prefix or "plan"))
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_") or "plan"
    prefix = "SprintPlan" if getattr(app, "_reg_mode", "existing") == "create" else "RegressionPlan"
    return f"{prefix}_{base}_{datetime.now():%Y%m%d-%H%M}"


def export_json(app):
    d = plan_payload(app)
    for s in d.get("stories", []):          # link each story id to its Azure work item
        s["url"] = _wi_url(d["project"], s["id"], d)
    p = os.path.join(_out_dir(), _stamp(app) + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    return p


def export_xlsx(app):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
    d = plan_payload(app)
    wb = Workbook()
    ws = wb.active
    ws.title = d.get("report_title", "Regression Plan")[:31]
    head = Font(bold=True, color="FFFFFF", name="Segoe UI")
    fill = PatternFill("solid", fgColor="3A57D6")          # brand indigo
    thin = Border(*[Side(style="thin", color="E6E8F1")] * 4)
    _AR = Alignment(horizontal="right", vertical="center")
    _AC = Alignment(horizontal="center", vertical="center")
    _AL = Alignment(horizontal="left", vertical="center", wrap_text=True)
    r = 1
    for k, v in (("Project", d["project"]), ("Test plan", d["plan_name"]),
                 ("Plan ID", d["plan_id"]),
                 ("Generated", d["generated"]),
                 ("Avg min / case", d["avg_minutes_per_case"]),
                 (strings.t("reg_resources"), d["resources_count"]),
                 ("Resource names", ", ".join(d["resource_names"]) or "—")):
        ws.cell(r, 1, k).font = Font(bold=True)
        ws.cell(r, 2, v)
        r += 1
    r += 1
    # Sprint Plan has no test-case counts (estimates are complexity-based), so the
    # cases column/total is dropped when total_cases is 0.
    show_cases = (d.get("total_cases") or 0) > 0
    cols = (["Feature", "Story ID", "Title", "State", "Priority"]
            + (["Test cases"] if show_cases else [])
            + ["Est. hours", "Assignee"])
    ncol = len(cols)
    _hours_col = ncol - 1
    _cases_col = 6 if show_cases else None
    for c, name in enumerate(cols, 1):
        cell = ws.cell(r, c, name)
        cell.font = head
        cell.fill = fill
        cell.alignment = _AC
    _header_row = r
    r += 1
    from collections import OrderedDict as _ODx
    feat_grps = _ODx()
    for s in d["stories"]:
        feat_grps.setdefault(s.get("feature_name") or "No Feature", []).append(s)
    feat_fill = PatternFill("solid", fgColor="EEE8FF")
    for feat_name, fstories in feat_grps.items():
        ws.cell(r, 1, feat_name).font = Font(bold=True, color="2940C2", name="Segoe UI")
        ws.cell(r, 1).fill = feat_fill
        for c2 in range(2, ncol + 1): ws.cell(r, c2).fill = feat_fill
        r += 1
        for s in fstories:
            vals = ([feat_name, s["id"], s["title"], s["state"],
                     _PRI_FULL.get(s["priority"], s["priority"])]
                    + ([s["cases"]] if show_cases else [])
                    + [s["hours"], s.get("assignee") or "—"])
            for c, v in enumerate(vals, 1):
                cell = ws.cell(r, c, v)
                cell.border = thin
                if c == 2:                                       # story id -> Azure link
                    cell.hyperlink = _wi_url(d["project"], s["id"], d)
                    cell.font = Font(color="3A57D6", underline="single")
                if c in (2, _hours_col) or c == _cases_col:      # ids / hours / cases
                    cell.alignment = _AR
                elif c in (4, 5):                                # state / priority
                    cell.alignment = _AC
                elif c == 3:                                      # title
                    cell.alignment = _AL
            r += 1
    ws.freeze_panes = ws.cell(_header_row + 1, 1).coordinate
    ws.cell(r, 5, "TOTAL").font = Font(bold=True)
    if show_cases:
        ws.cell(r, 6, d["total_cases"]).font = Font(bold=True)
    ws.cell(r, ncol - 1, d["total_hours"]).font = Font(bold=True)
    r += 2
    if d["workload"]:
        ws.cell(r, 1, "Resource workload").font = Font(bold=True, size=12)
        r += 1
        wl_cols = (["Resource", strings.t("reg_stories")] + (["Test cases"] if show_cases else [])
                   + ["Hours"])
        for c, name in enumerate(wl_cols, 1):
            cell = ws.cell(r, c, name)
            cell.font = head
            cell.fill = fill
        r += 1
        for w in d["workload"]:
            wvals = ([w["name"], w["stories"]]
                     + ([w.get("cases", 0)] if show_cases else []) + [w["hours"]])
            for c, v in enumerate(wvals, 1):
                ws.cell(r, c, v)
            r += 1
    _widths = [28, 12, 52, 14, 16] + ([12] if show_cases else []) + [12, 18]
    for c, wdt in zip("ABCDEFGH", _widths):
        ws.column_dimensions[c].width = wdt
    p = os.path.join(_out_dir(), _stamp(app) + ".xlsx")
    E.xlsx_literal_strings(wb)          # tracker titles must never become formulas
    wb.save(p)
    return p


def export_docx(app):
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.shared import OxmlElement, qn
    d = plan_payload(app)

    def _add_hyperlink(paragraph, url, text, color="3A57D6"):
        """python-docx has no native hyperlink API — build the w:hyperlink run by
        hand (external relationship + blue underlined run) so the story id links to
        its Azure work item."""
        r_id = paragraph.part.relate_to(
            url, "http://schemas.openxmlformats.org/officeDocument/2006/"
                 "relationships/hyperlink", is_external=True)
        link = OxmlElement("w:hyperlink")
        link.set(qn("r:id"), r_id)
        run = OxmlElement("w:r")
        rpr = OxmlElement("w:rPr")
        col = OxmlElement("w:color"); col.set(qn("w:val"), color); rpr.append(col)
        und = OxmlElement("w:u"); und.set(qn("w:val"), "single"); rpr.append(und)
        run.append(rpr)
        t = OxmlElement("w:t"); t.text = str(text); run.append(t)
        link.append(run)
        paragraph.append(link)
        return link
    doc = Document()
    try:
        _ns = doc.styles["Normal"]
        _ns.font.name = "Segoe UI"
        _ns.font.size = Pt(10)
    except Exception:
        pass

    def _sty(_t, _name):
        # Built-in table styles differ across python-docx template versions. If the
        # name isn't in this template, skip it instead of crashing the export.
        try:
            _t.style = _name
        except Exception:
            pass
    h = doc.add_heading(d.get("report_title", "Regression Test Plan"), level=0)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rn = sub.add_run(f"{d['plan_name'] or d['project']}")
    rn.font.size = Pt(11)
    rn.font.color.rgb = RGBColor(0x6A, 0x4D, 0xFF)
    meta = doc.add_table(rows=0, cols=2)
    _sty(meta, "Light List Accent 1")
    for k, v in (("Project", d["project"]), ("Test plan", d["plan_name"]),
                 ("Plan ID", str(d["plan_id"])),
                 ("Generated", d["generated"]),
                 (strings.t("reg_resources"), str(d["resources_count"])),
                 ("Resource names", ", ".join(d["resource_names"]) or "—"),
                 ("Effort model", f"{d['avg_minutes_per_case']} min/case "
                                   f"+ priority weighting")):
        cells = meta.add_row().cells
        cells[0].text = k
        cells[1].text = str(v)
        for p in cells[0].paragraphs:
            for x in p.runs:
                x.font.bold = True
    # Sprint Plan has no test-case counts → drop the cases column/totals.
    show_cases = (d.get("total_cases") or 0) > 0
    doc.add_heading(strings.t("reg_stories"), level=1)
    from collections import OrderedDict as _ODd
    feat_grps_d = _ODd()
    for s in d["stories"]:
        feat_grps_d.setdefault(s.get("feature_name") or "No Feature", []).append(s)
    _heads = (["Story", "Title", "State", "Priority"]
              + (["Test cases"] if show_cases else []) + ["Est. hours", "Assignee"])
    for feat_name, fstories in feat_grps_d.items():
        fh = doc.add_heading(f"Feature: {feat_name}", level=2)
        fh.runs[0].font.color.rgb = RGBColor(0x6A, 0x4D, 0xFF)
        tbl = doc.add_table(rows=1, cols=len(_heads))
        _sty(tbl, "Medium Shading 1 Accent 1")
        for i, hd in enumerate(_heads):
            tbl.rows[0].cells[i].text = hd
        for s in fstories:
            c = tbl.add_row().cells
            _vals = ([str(s["id"]), s["title"], s["state"],
                      _PRI_FULL.get(s["priority"], str(s["priority"]))]
                     + ([_cases_txt(s)] if show_cases else [])
                     + [str(s["hours"]), s.get("assignee") or "—"])
            _last = len(_vals) - 1
            for i, v in enumerate(_vals):
                if i == 0:                                  # story id -> Azure link
                    try:
                        _add_hyperlink(c[i].paragraphs[0],
                                       _wi_url(d["project"], s["id"], d), v)
                    except Exception:
                        c[i].text = v                        # fall back to plain text
                else:
                    c[i].text = v
                if i in (0, _last - 1) or (show_cases and i == 4):     # id / hours / cases
                    _al = WD_ALIGN_PARAGRAPH.RIGHT
                elif i in (2, 3):                                       # state / priority
                    _al = WD_ALIGN_PARAGRAPH.CENTER
                else:
                    _al = WD_ALIGN_PARAGRAPH.LEFT
                for _p in c[i].paragraphs:
                    _p.alignment = _al
        doc.add_paragraph()
    doc.add_paragraph()
    tot = doc.add_table(rows=0, cols=2)
    _sty(tot, "Light List Accent 1")
    _tot_rows = ([("Total stories", d["total_stories"])]
                 + ([("Total test cases", d["total_cases"])] if show_cases else [])
                 + [("Total estimated hours", d["total_hours"]),
                    ("Hours per resource (target)", d["hours_per_person"])])
    for k, v in _tot_rows:
        cells = tot.add_row().cells
        cells[0].text = k
        cells[1].text = str(v)
        for p in cells[0].paragraphs:
            for x in p.runs:
                x.font.bold = True
    if d["workload"]:
        doc.add_heading("Resource workload", level=1)
        _wh = (["Resource", strings.t("reg_stories")] + (["Test cases"] if show_cases else [])
               + ["Hours"])
        wt = doc.add_table(rows=1, cols=len(_wh))
        _sty(wt, "Medium Shading 1 Accent 1")
        for i, hd in enumerate(_wh):
            wt.rows[0].cells[i].text = hd
        for w in d["workload"]:
            c = wt.add_row().cells
            _wv = ([w["name"], str(w["stories"])]
                   + ([str(w.get("cases", 0))] if show_cases else []) + [str(w["hours"])])
            for i, v in enumerate(_wv):
                c[i].text = v
    foot = doc.add_paragraph()
    fr = foot.add_run("Generated by QA Studio · effort references existing "
                      "test cases only.")
    fr.font.size = Pt(8)
    fr.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
    p = os.path.join(_out_dir(), _stamp(app) + ".docx")
    doc.save(p)
    return p


_PDF_FONT_NAME = None


def _pdf_font():
    """Register an Arabic-capable TTF for reportlab ONCE and return its name.
    reportlab's built-in fonts have no Arabic glyphs, so Arabic story titles
    rendered as blank — making the PDF look empty. Falls back to Helvetica
    (Latin-only) if no suitable font is found."""
    global _PDF_FONT_NAME
    if _PDF_FONT_NAME is not None:
        return _PDF_FONT_NAME
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        for fp in (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\tahoma.ttf",
                   r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\ARIALUNI.TTF",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if os.path.exists(fp):
                pdfmetrics.registerFont(TTFont("PlanFont", fp))
                _PDF_FONT_NAME = "PlanFont"
                return _PDF_FONT_NAME
    except Exception:
        pass
    _PDF_FONT_NAME = "Helvetica"
    return _PDF_FONT_NAME


def _ar(s):
    """Shape Arabic text (connected glyphs + RTL order) for the PDF when the
    reshaper libs are present; otherwise return it unchanged."""
    s = "" if s is None else str(s)
    if not any('؀' <= c <= 'ۿ' for c in s):
        return s
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(s))
    except Exception:
        return s


def export_pdf(app):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer)
    from reportlab.lib.styles import getSampleStyleSheet
    d = plan_payload(app)
    p = os.path.join(_out_dir(), _stamp(app) + ".pdf")
    doc = SimpleDocTemplate(p, pagesize=A4, topMargin=18 * mm, bottomMargin=18 * mm)
    styles = getSampleStyleSheet()
    _fn = _pdf_font()
    for _sn in ("Title", "Normal", "Heading2"):
        try: styles[_sn].fontName = _fn
        except Exception: pass
    from reportlab.lib.styles import ParagraphStyle
    _id_style = ParagraphStyle("wid", parent=styles["Normal"], fontName=_fn,
                               fontSize=7.5, alignment=1,        # 1 = centered
                               textColor=colors.HexColor("#3A57D6"))

    def _id_cell(sid):                       # story id -> clickable Azure link
        return Paragraph(
            f'<link href="{_wi_url(d["project"], sid, d)}"><u>{sid}</u></link>', _id_style)
    from xml.sax.saxutils import escape as _xml_escape   # Paragraph text is markup
    elems = [Paragraph(_ar(_xml_escape(d.get("report_title") or "Regression Test Plan")), styles["Title"]),
             Paragraph(_ar(_xml_escape(d['plan_name'] or d['project'])),
                       styles["Normal"]),
             Spacer(1, 8 * mm)]
    # Sprint Plan has no test-case counts → drop the cases column/total.
    show_cases = (d.get("total_cases") or 0) > 0
    data = [["Story", "Title", "State", "Pri"]
            + (["Cases"] if show_cases else []) + ["Hours", "Assignee"]]
    for s in d["stories"]:
        data.append([_id_cell(s["id"]), _ar((s["title"] or "")[:38]), _ar(s["state"]),
                     str(s["priority"])]
                    + ([_cases_txt(s)] if show_cases else [])
                    + [str(s["hours"]), _ar(s.get("assignee") or "—")])
    data.append(["", "", "", "TOT"]
                + ([str(d["total_cases"])] if show_cases else [])
                + [str(d["total_hours"]), ""])
    _cw = [18*mm, 54*mm, 22*mm, 10*mm] + ([14*mm] if show_cases else []) + [14*mm, 28*mm]
    tbl = Table(data, colWidths=_cw, repeatRows=1)
    _pri_col = 3
    _cases_col = 4 if show_cases else None
    tbl.setStyle(TableStyle([
        # header: brand indigo band, white, centered
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#3A57D6")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("FONTNAME", (0, 0), (-1, -1), _fn),
        ("FONTSIZE", (0, 0), (-1, 0), 8),
        ("FONTSIZE", (0, 1), (-1, -1), 7.5),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E6E8F1")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor("#2C44BE")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2),
         [colors.white, colors.HexColor("#F6F8FC")]),
        # alignment by meaning: story id centred, numerics right, pri centred
        ("ALIGN", (0, 1), (0, -1), "CENTER"),          # story id
        ("ALIGN", (_pri_col, 1), (_pri_col, -1), "CENTER"),  # priority
        ("ALIGN", (-2, 1), (-2, -1), "RIGHT"),         # hours
        ("TEXTCOLOR", (-2, 1), (-2, -1), colors.HexColor("#181A24")),
        # totals row
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EEF1FF")),
        ("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.HexColor("#3A57D6")),
        ("TEXTCOLOR", (0, -1), (-1, -1), colors.HexColor("#2940C2")),
    ] + ([("ALIGN", (_cases_col, 1), (_cases_col, -1), "RIGHT")] if _cases_col else [])))
    elems += [tbl, Spacer(1, 6 * mm)]
    if d["workload"]:
        wd = [["Resource", strings.t("reg_stories")] + (["Test cases"] if show_cases else []) + ["Hours"]] + \
             [[_ar(w["name"]), str(w["stories"])] + ([str(w.get("cases", 0))] if show_cases else [])
              + [str(w["hours"])] for w in d["workload"]]
        _wcw = [55*mm, 25*mm] + ([30*mm] if show_cases else []) + [25*mm]
        wt = Table(wd, colWidths=_wcw, repeatRows=1)
        wt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#3A57D6")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            ("FONTNAME", (0, 0), (-1, -1), _fn),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E6E8F1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#F6F8FC")]),
            ("ALIGN", (1, 1), (-1, -1), "RIGHT"),   # numeric columns
        ]))
        elems += [Paragraph(_ar("Resource workload"), styles["Heading2"]), wt]
    doc.build(elems)
    return p


EXPORTERS = {"docx": export_docx, "xlsx": export_xlsx,
             "json": export_json, "pdf": export_pdf}
_MISSING_DEP = {"xlsx": "openpyxl  ·  pip install openpyxl",
                "docx": "python-docx  ·  pip install python-docx",
                "pdf":  "reportlab  ·  pip install reportlab"}


def _export_row(app, set_status=None):
    """Export buttons for the sprint report. Each saves via the shared exporter
    (which now reads the mode-aware payload) into ~/QA Studio/Regression Plans.

    set_status(kind, text) -- if provided, called in-place instead of render().
    """
    from main import green_btn, ghost_btn

    def _notify(kind, text):
        app._cp_msg = (kind, text)
        try:
            app.ui_safe(lambda k=kind, t=text: (app._toast(t) if k == "ok"
                                                else app._err(t)))
            return
        except Exception:
            pass
        if set_status is not None:
            try:
                app.ui_safe(lambda k=kind, t=text: set_status(k, t))
                return
            except Exception:
                pass
        app.ui_safe(app.render)

    def _go(fmt):
        def _do(e):
            if not app._cp_rows:
                _notify("err", "Pick a sprint first.")
                return

            def _selected(dest):
                def work():
                    try:
                        path = EXPORTERS[fmt](app)
                        target = dest if dest.lower().endswith("." + fmt) else dest + "." + fmt
                        import shutil
                        if os.path.abspath(target) != os.path.abspath(path):
                            shutil.move(path, target)
                        path = target
                        try:
                            import platform_caps as _pc
                            if _pc.needs_download():
                                app.ui_safe(lambda p=path, f=fmt: app._mobile_download_popup(
                                    p, f"{f.upper()} export ready"))
                                _notify("ok", f"{fmt.upper()} ready — tap Download to save it.")
                            else:
                                _pc.open_folder(os.path.dirname(path))
                                _notify("ok", f"Saved: {path}")
                        except Exception:
                            _notify("ok", f"Saved: {path}")
                    except ModuleNotFoundError:
                        _notify("err", f"Missing dependency: {_MISSING_DEP.get(fmt, fmt)}")
                    except Exception as ex:
                        import traceback as _tb
                        _perf_log(f"sprint export {fmt} FAILED:\n{_tb.format_exc()}")
                        _notify("err", f"Export failed: {str(ex)[:160]}")
                threading.Thread(target=work, daemon=True).start()

            image_assets.choose_save_path(
                app, strings.t("reg_save_dialog_title"), _stamp(app) + "." + fmt,
                [fmt], _selected,
                lambda: _notify("err", strings.t("file_picker_unavailable")))
        return _do

    def _exp_btn(label, icon, color, fmt):
        return ft.OutlinedButton(
            content=ft.Row([ft.Icon(icon, size=17, color=color),
                            ft.Text(label, size=13.5, weight=ft.FontWeight.W_600,
                                    color=T.INK)],
                           spacing=8, tight=True),
            on_click=_go(fmt), height=44,
            style=ft.ButtonStyle(
                bgcolor={"": T.CARD},
                side=ft.BorderSide(1, T.BORDER),
                shape=ft.RoundedRectangleBorder(radius=T.R),
                padding=ft.Padding.symmetric(horizontal=15, vertical=0)))

    import platform_caps as _pc_exp
    _exp_row = [
        _exp_btn("Word", ft.Icons.DESCRIPTION, T.BRAND_GRAD_1, "docx"),
        _exp_btn("Excel", ft.Icons.TABLE_CHART, T.GREEN, "xlsx"),
        _exp_btn("PDF", ft.Icons.PICTURE_AS_PDF, T.RED, "pdf"),
    ]
    # JSON is a developer/interchange format with no use on a phone (no local
    # tooling to open it) — excluded on mobile per request; desktop keeps it.
    if not _pc_exp.is_mobile():
        _exp_row.append(_exp_btn("JSON", ft.Icons.DATA_OBJECT, T.STORY, "json"))
    btns = ft.Row(_exp_row, spacing=8, wrap=True)

    _m_kind = app._cp_msg[0] if app._cp_msg else "ok"
    _m_text = app._cp_msg[1] if app._cp_msg else ""
    _m_col = T.GREEN if _m_kind == "ok" else T.RED
    _status_icon = ft.Icon(
        ft.Icons.CHECK_CIRCLE if _m_kind == "ok" else ft.Icons.ERROR_OUTLINE,
        size=15, color=_m_col)
    _status_text = _txt(_m_text, color=_m_col, size=12, expand=True)
    status = ft.Container(
        ft.Row([_status_icon, _status_text], spacing=8),
        padding=10, border_radius=T.R, margin=ft.Margin.only(top=10),
        bgcolor=T.CARD, border=ft.Border.all(1, T.BORDER_2),
        visible=bool(app._cp_msg))

    if set_status is None:
        # legacy: caller didn't provide a callback, nothing to wire
        pass
    # Note: set_status wiring happens externally after this returns

    return ft.Column([btns, status], spacing=0), status


# ═══════════════════════════════════════════════════════════════════════════════
#  UI helpers
# ═══════════════════════════════════════════════════════════════════════════════
def _pill(text, fg, bg):
    return ft.Container(ft.Text(text, size=11, weight=ft.FontWeight.BOLD, color=fg),
                        padding=ft.Padding.symmetric(vertical=2, horizontal=8),
                        bgcolor=bg, border_radius=20)


def _state_pill(state):
    s = (state or "").lower()
    if s in ("closed", "done", "resolved", "completed"):
        return _pill(state, T.GREEN, T.GREEN_SOFT)
    if s in ("active", "in progress", "committed"):
        return _pill(state, T.VIOLET_INK, T.VIOLET_SOFT)
    return _pill(state or "—", T.INK_2, T.CARD_2)


def _pri_pill(pri):
    if pri == 1:
        return _pill("P1", T.RED, T.RED_SOFT)
    if pri == 2:
        return _pill("P2", T.AMBER, T.AMBER_SOFT)
    if pri == 4:
        return _pill("P4", T.GREEN, T.GREEN_SOFT)
    return _pill(f"P{pri}", T.INK_2, T.CARD_2)


def _txt(s, **kw):
    kw.setdefault("size", 12)
    return ft.Text(s, **kw)


def _id_link(app, sid, **kw):
    """Story id rendered as a clickable link to the story in its OWN tracker —
    the in-app plan tables, mirroring the hyperlinks already in the exports.
    Routed through the backend seam (`item_url`) so a Jira-sourced backend links
    to Jira rather than a dev.azure.com URL that doesn't exist. Opens via
    app._open_url (OS browser). Falls back to plain text on any error."""
    _store = backend_setup.story_store_label(app)
    kw.setdefault("tooltip", f"Open story {sid} in {_store}")
    txt = _txt(str(sid), **kw)
    try:
        url = backend_setup.item_url(app, sid) or _wi_url(app.project, sid)
    except Exception:
        return txt
    return ft.GestureDetector(content=txt,
                              on_tap=lambda e: app._open_url(url),
                              mouse_cursor=ft.MouseCursor.CLICK)


def _chip_hover(e):
    """Shared hover feedback for chips across the app — a small scale pop. Pair with
    `on_hover=_chip_hover, animate_scale=120` on a chip Container."""
    try:
        e.control.scale = 1.06 if (e.data in (True, "true", "True")) else 1.0
        e.control.update()
    except Exception:
        pass


def _clear_chip(on_click, label="Clear all"):
    """Small trailing 'clear all' pill placed after a row of selection chips."""
    return ft.Container(
        ft.Row([ft.Icon(ft.Icons.CLOSE_ROUNDED, size=12, color=T.INK_3),
                ft.Text(label, size=11, weight=ft.FontWeight.BOLD, color=T.INK_3)],
               spacing=4, tight=True),
        padding=ft.Padding.symmetric(vertical=4, horizontal=10),
        border_radius=999, border=ft.Border.all(1, T.BORDER_2),
        on_click=on_click, tooltip=strings.t("reg_remove_all"),
        on_hover=_chip_hover, animate_scale=120)


def _feature_header(app, label, count, collapsed, on_toggle):
    """Polished, whole-row-clickable feature-group header for the plan tables: a
    violet gradient icon chip, the feature name, a count badge, and a chevron on the
    right, on a soft violet-tinted card. Clicking anywhere toggles collapse (an ink
    ripple gives click feedback)."""
    chev = (ft.Icons.KEYBOARD_ARROW_RIGHT if collapsed
            else ft.Icons.KEYBOARD_ARROW_DOWN)
    icon_chip = ft.Container(
        ft.Icon(ft.Icons.FOLDER_ROUNDED, size=15, color="#FFFFFF"),
        width=28, height=28, border_radius=9, alignment=ft.Alignment.CENTER,
        gradient=ft.LinearGradient(begin=ft.Alignment.TOP_LEFT,
                                   end=ft.Alignment.BOTTOM_RIGHT,
                                   colors=[T.VIOLET, T.VIOLET_INK]),
        shadow=ft.BoxShadow(blur_radius=8, spread_radius=-3, offset=ft.Offset(0, 3),
                            color=ft.Colors.with_opacity(0.40, T.VIOLET)))
    # Chevron slot: swapped for a small spinner the moment the header is
    # clicked, then the (slow, big-plan) rebuild runs off the UI thread. The
    # rebuild replaces this header, so the spinner goes away by itself.
    chev_slot = ft.Container(ft.Icon(chev, size=22, color=T.VIOLET_INK),
                             width=22, height=22, alignment=ft.Alignment.CENTER)
    busy = {"on": False}

    def _clicked(e):
        if busy["on"]:
            return                     # ignore double-clicks while rebuilding
        busy["on"] = True
        try:
            chev_slot.content = ft.ProgressRing(width=16, height=16, stroke_width=2,
                                                color=T.VIOLET_INK)
            chev_slot.update()
        except Exception:
            pass

        def work():
            try:
                on_toggle(e)
            finally:
                busy["on"] = False
        # ui_safe = the app's serialized off-event-loop runner for UI work,
        # so the spinner paints before the rebuild starts.
        runner = getattr(app, "ui_safe", None)
        if callable(runner):
            runner(work)
        else:
            work()
    count_badge = ft.Container(
        ft.Text(f"{count} {'story' if count == 1 else 'stories'}",
                size=11, weight=ft.FontWeight.W_800, color=T.VIOLET_INK),
        padding=ft.Padding.symmetric(vertical=3, horizontal=10), border_radius=999,
        bgcolor=ft.Colors.with_opacity(0.14, T.VIOLET))
    return ft.Container(
        ft.Row([
            icon_chip,
            ft.Row([_txt(label, size=13, weight=ft.FontWeight.W_900, color=T.INK,
                         no_wrap=True),
                    count_badge],
                   spacing=10, expand=True,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            chev_slot,
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        on_click=_clicked, ink=True,
        tooltip=strings.t("reg_collapse_expand"),
        padding=ft.Padding.only(left=10, right=12, top=9, bottom=9),
        margin=ft.Margin.only(top=10, bottom=4, left=2, right=2),
        gradient=ft.LinearGradient(
            begin=ft.Alignment.CENTER_LEFT, end=ft.Alignment.CENTER_RIGHT,
            colors=[ft.Colors.with_opacity(0.13, T.VIOLET),
                    ft.Colors.with_opacity(0.04, T.VIOLET)]),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.40, T.VIOLET)),
        border_radius=12,
        shadow=ft.BoxShadow(blur_radius=12, spread_radius=-5, offset=ft.Offset(0, 5),
                            color=ft.Colors.with_opacity(0.16, T.VIOLET)))


def _avatar(name, size=26):
    """Round initial-avatar; colour is stable per name."""
    init, col = _av(name)
    return ft.Container(
        ft.Text(init, size=int(size * 0.42), weight=ft.FontWeight.BOLD, color="#FFFFFF"),
        width=size, height=size, bgcolor=col, border_radius=size,
        alignment=ft.Alignment.CENTER)


def _bar(frac, color=T.VIOLET, h=7):
    """Proportional fill bar (animates smoothly when its weight changes)."""
    f = max(1, int(round((frac or 0) * 100)))
    e = max(0, 100 - f)
    fill = ft.Container(height=h, bgcolor=color, border_radius=4, expand=f,
                        animate=700)
    inner = [fill] + ([ft.Container(expand=e)] if e > 0 else [])
    return ft.Container(ft.Row(inner, spacing=0), bgcolor=T.BORDER_2,
                        border_radius=4, height=h, clip_behavior=ft.ClipBehavior.HARD_EDGE)


def _kpi_tile(label, value, accent=None, sub=None):
    """sub: optional small caption under the main value (e.g. "≈ 12.3 workdays")
    — kept as a separate line rather than crammed onto the value itself, which
    is what made hours+days ("591.46 h · 73.93d") wrap awkwardly mid-number."""
    accent = accent if accent is not None else T.INK   # call-time (theme-aware)
    try:
        from main import grad_text
        _stops = T.GRAD_GREEN if accent == T.GREEN else T.GRAD_LOGO
        _num = grad_text(value, size=23, weight=ft.FontWeight.BOLD,
                         stops=_stops, font_family=T.F_MONO)
    except Exception:
        _num = ft.Text(value, size=23, weight=ft.FontWeight.BOLD, color=accent,
                       font_family=T.F_MONO)
    _col = [ft.Text(label, size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3), _num]
    if sub:
        _col.append(ft.Text(sub, size=11, weight=ft.FontWeight.W_500, color=T.INK_3))
    return ft.Container(
        ft.Column(_col, spacing=4),
        expand=True, padding=14, bgcolor=T.CARD,
        border_radius=T.R, border=ft.Border.all(1, T.BORDER_2),
        shadow=ft.BoxShadow(blur_radius=16, spread_radius=-10, offset=ft.Offset(0, 6),
                            color=ft.Colors.with_opacity(0.08, "#1B1F3A")))


def kpi_tiles_mobile(tiles, width=152):
    """On mobile, swap each _kpi_tile's expand=True for a FIXED width so a
    wrap Row can hold them (Flutter's Wrap rejects Expanded children). No-op
    on desktop. Use this INSIDE a tile-builder whose result feeds an
    in-place-refreshed strip (kpi_strip.controls = builder()), so the mobile
    sizing survives every refresh; pair it with wrap=is_mobile() on the Row."""
    import platform_caps as _pc
    if _pc.is_mobile():
        for t in tiles:
            try:
                t.expand = None
                t.width = width
            except Exception:
                pass
    return tiles


def kpi_row(tiles, spacing=14):
    """Responsive KPI/stat strip for a strip built ONCE (no in-place refresh).
    Desktop: an equal-share Row (tiles keep their built-in expand=True).
    Mobile: fixed-width tiles that WRAP to multiple lines — the plain expand
    Row char-wrapped every label to slivers ("ORI/GIN/AL/ESTI/MAT/E") on a
    ~390px phone. All tiles stay visible; no horizontal scroll needed."""
    import platform_caps as _pc
    if not _pc.is_mobile():
        return ft.Row(tiles, spacing=spacing)
    return ft.Row(kpi_tiles_mobile(tiles), spacing=10, wrap=True, run_spacing=10)


def kpi_pairs(tiles, spacing=10, width=180):
    """MOBILE: TWO KPI tiles per line for the GENERATED PLAN cards (STORIES /
    TEST CASES / TOTAL EFFORT / PER PERSON and the per-person workload tiles),
    in a HORIZONTALLY SCROLLABLE row — swipe sideways rather than squeezing.

    Two earlier approaches were wrong, in opposite directions:
      1. kpi_tiles_mobile's fixed 152px + wrap: inside the plan card the usable
         width is only ~306 logical px on a ~390px phone, and 2*152 + 10 = 314 —
         two tiles missed fitting by ~8px, so EVERY tile wrapped onto its own
         line (the reported "one card per line").
      2. expand=True pairs: always 2 per line, but each tile then got only
         ~148px and the CONTENT shrank/wrapped ("2365.72 h" broke across two
         lines).
    So: keep the tiles at a comfortable fixed width that fits their values on
    one line, put the pair in a scroll=AUTO Row, and let the row overflow. Both
    tiles are on the same line and nothing is compressed; if the pair is wider
    than the card, you swipe it.

    Returns a LIST OF ROWS (feed it to a Column, and to that Column's .controls
    on in-place refresh). Desktop: one equal-share Row, unchanged."""
    import platform_caps as _pc
    if not _pc.is_mobile():
        return [ft.Row(tiles, spacing=14)]
    rows = []
    for i in range(0, len(tiles), 2):
        pair = list(tiles[i:i + 2])
        for t in pair:
            try:
                t.expand = None      # never stretch/compress to fit the row —
                t.width = width      # a fixed comfortable width + scroll instead
            except Exception:
                pass
        rows.append(ft.Row(pair, spacing=spacing, scroll=ft.ScrollMode.AUTO,
                           vertical_alignment=ft.CrossAxisAlignment.START,
                           tight=True))
    return rows


def hscroll_table(header, rows_col, min_width, mobile=None):
    """Wrap a fixed-column-width table (header row + rows column) in a
    HORIZONTAL scroll on mobile. Data tables can't wrap or stack, and their
    last flexible column otherwise collapses to a char-wrapping sliver on a
    phone (the "T/A/S/K" header bug) — so every column must carry a FIXED
    width and the whole block scrolls sideways within the card, exactly the
    pattern AI Usage's results table already uses. `min_width` = the sum of
    the column widths + spacing/padding. Desktop: returned unchanged (the
    wide window fits it)."""
    import platform_caps as _pc
    m = _pc.is_mobile() if mobile is None else mobile
    block = ft.Column([header, rows_col], spacing=0,
                      width=(min_width if m else None))
    if not m:
        return block
    return ft.Row([block], scroll=ft.ScrollMode.AUTO, spacing=0,
                  vertical_alignment=ft.CrossAxisAlignment.START)


def locked_state(app, title, sub, msg, icon=None, steps=None):
    """Shared centered 'connect / select first' screen (also used by Automation).

    `steps` is an optional list of (icon, label) tuples shown as a 3-step path.
    """
    from main import primary_btn
    icon = icon or ft.Icons.LINK_OFF
    steps = steps or [(ft.Icons.TUNE, "Connect"),
                      (ft.Icons.CHECKLIST, "Select"),
                      (ft.Icons.AUTO_AWESOME, "Generate")]

    # "scanning for a connection" card — ft.ProgressBar(value=None) animates natively in Flet
    scan_card = ft.Container(
        ft.Column([
            ft.Container(ft.Icon(icon, size=28, color=T.VIOLET),
                         width=60, height=60, bgcolor=T.VIOLET_SOFT, border_radius=18,
                         alignment=ft.Alignment.CENTER),
            ft.Container(height=16),
            ft.ProgressBar(value=None, color=T.VIOLET, bgcolor=T.BORDER_2,
                           bar_height=6, border_radius=99, width=224),
            ft.Container(height=10),
            ft.Text(strings.t("reg_scanning_conn"), size=11, color=T.INK_3,
                    weight=ft.FontWeight.W_500, font_family=T.F_MONO),
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=0),
        width=296, padding=ft.Padding.symmetric(vertical=20, horizontal=26),
        bgcolor=T.CARD, border=ft.Border.all(1, T.BORDER_2), border_radius=22)

    pill = ft.Container(
        ft.Row([ft.Container(width=7, height=7, border_radius=7, bgcolor=T.STORY),
                ft.Text(strings.t("reg_awaiting_conn"), size=11, weight=ft.FontWeight.BOLD,
                        color=T.STORY)], spacing=7, tight=True),
        padding=ft.Padding.symmetric(vertical=6, horizontal=12),
        bgcolor=T.VIOLET_SOFT, border_radius=999,
        border=ft.Border.all(1, "#E0E5FF"))

    def _step(ic, label):
        return ft.Container(ft.Column([
            ft.Container(ft.Icon(ic, size=18, color=T.VIOLET), width=44, height=44,
                         bgcolor=T.VIOLET_SOFT, border_radius=13,
                         alignment=ft.Alignment.CENTER,
                         border=ft.Border.all(1, "#E0E5FF")),
            ft.Text(label, size=12, weight=ft.FontWeight.BOLD, color=T.INK_2),
        ], spacing=8, horizontal_alignment=ft.CrossAxisAlignment.CENTER), width=110)

    path = ft.Row([_step(ic, lab) for ic, lab in steps],
                  alignment=ft.MainAxisAlignment.CENTER, spacing=0)

    body = ft.Container(
        ft.Column([
            scan_card,
            ft.Container(height=12), pill,
            ft.Container(height=10),
            ft.Text(strings.t("reg_few_things_first"), size=20, weight=ft.FontWeight.BOLD,
                    color=T.INK),
            ft.Container(height=8),
            ft.Container(ft.Text(msg, size=13.5, color=T.INK_2,
                                 text_align=ft.TextAlign.CENTER), width=470),
            ft.Container(height=16), path,
            ft.Container(height=18),
            primary_btn(strings.t("reg_go_to_setup"), icon=ft.Icons.ARROW_FORWARD,
                        on_click=lambda e: app.goto("setup")),
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER,
           alignment=ft.MainAxisAlignment.CENTER, tight=True),
        alignment=ft.Alignment.CENTER, expand=True,
        padding=ft.Padding.symmetric(vertical=18, horizontal=20))
    return app.shell(title, sub, body)


# ═══════════════════════════════════════════════════════════════════════════════
#  SCREEN
# ═══════════════════════════════════════════════════════════════════════════════
def _init(app):
    for k, v in (("_reg_plans_selected", []), ("_reg_plan_stories", []),
                 ("_reg_stories_loading", False), ("_reg_selected", []),
                 ("_reg_plan_open", False), ("_reg_story_open", False),
                 ("_reg_effort_mode", True),
                 ("_cp_sprint_open", False),
                 ("_reg_selected_rows", []), ("_reg_res_names", []),
                 ("_reg_res_count", None), ("_reg_busy", False),
                 ("_reg_export_msg", None), ("_reg_calc_msg", None),
                 ("_reg_email_to", ""), ("_reg_emailing", False),
                 ("_reg_plans_loading", False),
                 ("_reg_mode", "existing"),
                 ("_cp_iterations", []), ("_cp_iter_loading", False),
                 ("_cp_sprint_paths", []), ("_cp_sprint_name", ""),
                 ("_cp_stories_loading", False), ("_cp_enriching", False),
                 ("_cp_ai_scored", None), ("_cp_ai_total", 0), ("_cp_ai_unscored", None),
                 ("_cp_rows", []), ("_cp_all_rows", []),
                 ("_cp_story_ids", []), ("_cp_story_open", False),
                 ("_cp_res_names", []),
                 ("_cp_est_min", 1.0), ("_cp_est_max", 8.0),
                 ("_cp_res_count", None), ("_cp_calculated", False),
                 ("_cp_calc_msg", None),
                 ("_cp_msg", None), ("_cp_assigning", False),
                 ("_cp_busy", False),
                 ("_cp_email_to", ""), ("_cp_emailing", False),
                 ("_cp_collapsed_features", set()),
                 ("_cp_table_page", 0),
                 ("_reg_suite_cache", {}),
                 ("_reg_table_page", 0),
                 ("_reg_story_features", {}),
                 ("_reg_feature_name_cache", {}),
                 ("_reg_case_count_cache", {}),
                 ("_reg_collapsed_features", set()),
                 ("_reg_meta_cache", {})):
        if not hasattr(app, k):
            setattr(app, k, v)


def _auto_init(app):
    """State for the Automation screen's own 'Source & stories' section — kept
    separate from _reg_/_cp_ state (own plans/stories selection, independent of
    Setup's project-wide plan_id/story_ids) so unlocking Automation no longer
    depends on anything having been picked on Setup."""
    for k, v in (("_auto_plans_selected", []), ("_auto_plan_stories", []),
                 ("_auto_stories_loading", False), ("_auto_selected", []),
                 ("_auto_plan_open", False), ("_auto_story_open", False),
                 ("_auto_plans_loading", False), ("_auto_stories_gen", 0),
                 ("_auto_plan_invalid", False), ("_auto_story_invalid", False),
                 ("_auto_email_to", ""), ("_auto_email_open", False)):
        if not hasattr(app, k):
            setattr(app, k, v)


def _sprint_num(text):
    """Pull a clean 'Sprint N' out of an iteration path or plan name; '' if none."""
    m = re.search(r"[Ss]print\s*\d+", text or "")
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else ""


def _sprint_range_label(labels):
    """Compact multi-sprint label for the email report and every export
    (xlsx/docx/pdf/json all consume plan_payload()'s "plan_name" field, so
    fixing it here is enough for all of them at once): "Sprint 1 to Sprint 4"
    instead of listing every one out ("Sprint 1, Sprint 2, Sprint 3, Sprint 4").
    Only labels that actually parse as "Sprint N" get compressed into the
    range; anything else (a custom, non-numbered plan name) is left alone and
    appended as-is, comma-separated, since there's no sensible range for it."""
    uniq = list(dict.fromkeys(l for l in labels if l))   # de-dup, keep order
    if not uniq:
        return ""
    if len(uniq) == 1:
        return uniq[0]
    numbered, other = [], []
    for lbl in uniq:
        m = re.search(r"\d+", lbl)
        if m and re.search(r"[Ss]print", lbl):
            numbered.append((int(m.group(0)), lbl))
        else:
            other.append(lbl)
    parts = []
    if numbered:
        numbered.sort(key=lambda t: t[0])
        parts.append(numbered[0][1] if len(numbered) == 1
                     else f"{numbered[0][1]} to {numbered[-1][1]}")
    parts.extend(other)
    return ", ".join(parts)


def _repaint_unless_open(app, open_attr, sync_attr=None):
    """Repaint the screen — but if the named dropdown is OPEN, DEFER the render.
    A full render rebuilds the open multiselect panel and snaps its list back to
    the top (the 'scroll up on tick' bug). The picker's close (field-click OR
    click-away) flushes the pending render via app._flush_deferred_render().

    sync_attr (optional): name of an app-level in-place sync callable (the same
    dynamic-cell pattern used for Setup's story picker — see DEV_ROADMAP
    cont'd #22/#23). When present and callable, prefer it over a full render:
    a background story-load finishing is a narrow content change, not a
    reason to rebuild the whole screen (cards, table, KPIs, everything). Falls
    back to a full render if the in-place sync isn't available or raises."""
    if getattr(app, open_attr, False):
        app._deferred_render = True
        return
    _sync = getattr(app, sync_attr, None) if sync_attr else None
    if callable(_sync):
        try:
            app.ui_safe(_sync)
            return
        except Exception:
            pass
    app.ui_safe(app.render)


def _reload_plan_stories(app):
    """Aggregate the user stories that live in the currently-selected test plans
    (their requirement suites). Runs off the UI thread."""
    if not (app.connected and app.project):
        return                      # no connection → don't load/re-render (viewers)
    plans = list(app._reg_plans_selected or [])
    # Cancellation token: every (re)load bumps this; an in-flight fetch whose token
    # is stale must NOT apply its results. So select-all then deselect-all stops the
    # old fetch from repopulating the list instead of waiting for it to finish.
    app._reg_stories_gen = getattr(app, "_reg_stories_gen", 0) + 1
    _gen = app._reg_stories_gen
    if not plans:
        app._reg_plan_stories = []
        app._reg_stories_loading = False
        _repaint_unless_open(app, "_reg_plan_open", "_sync_reg_story_cell")
        return
    app._reg_stories_loading = True
    _repaint_unless_open(app, "_reg_plan_open", "_sync_reg_story_cell")

    def _work():
        import concurrent.futures as _cf_reload

        # Keyed cache (PERF-plan step 4): re-selecting a plan reuses its stories
        # instead of re-hitting Azure. Cleared on connect/disconnect, user switch,
        # and the Settings "Clear caches" button.
        _pcache = getattr(app, "_reg_plan_cache", None)
        if _pcache is None:
            _pcache = app._reg_plan_cache = {}

        def _fetch_one_plan(p):
            pid = p["id"]
            hit = _pcache.get(pid)
            if hit is not None:
                return pid, hit[0], hit[1]
            # Fetch sprint label + stories for each plan concurrently.
            # Sprint label: only Azure (and the Azure→TestRail hybrid, whose
            # stories still come from Azure) has a plan endpoint carrying the
            # iteration. Other backends fall back to the label the adapter
            # already supplied on the plan dict, instead of this UI layer
            # building a dev.azure.com URL that would 404 on them.
            if backend_setup.reads_stories_from_azure(getattr(app, "creds", {}) or {}):
                try:
                    pj = E._azure_get(f"https://dev.azure.com/{E.AZURE_ORG}/{app.project}"
                                      f"/_apis/testplan/plans/{p['id']}?api-version=7.0")
                    itr = pj.get("iteration") or ""
                    sprint = _sprint_num(itr) or _sprint_num(p.get("name", "")) \
                        or itr.split("\\")[-1]
                except Exception:
                    sprint = p.get("sprint", "")
            else:
                sprint = p.get("sprint", "") or _sprint_num(p.get("name", "")) or ""
            try:
                stories = backend_setup.fetch_stories_for_plan(app, p["id"])
            except Exception:
                stories = []
            _pcache[pid] = (sprint, stories)
            return pid, sprint, stories

        agg, seen = [], set()
        with _cf_reload.ThreadPoolExecutor(max_workers=min(8, len(plans))) as ex:
            plan_results = list(ex.map(_fetch_one_plan, plans))

        plan_sprint = {pid: sprint for pid, sprint, _ in plan_results}
        for p in plans:
            p["sprint"] = plan_sprint.get(p["id"], p.get("sprint", ""))

        for pid, sprint, stories in plan_results:
            for s in stories:
                key = s["id"]   # dedupe by story id (a story in 2 plans = one entry)
                if key in seen:
                    continue
                seen.add(key)
                # group under the PLAN's sprint (what the user picked), not the
                # story's own iteration — so only selected sprints appear
                agg.append({"id": s["id"], "title": s.get("title", ""),
                            "sprint": sprint or _sprint_num(s.get("sprint", "")),
                            "plan_id": pid})
        # group by sprint then id so the picker lists them clustered by sprint
        E.sort_stories_by_board(getattr(app, "project", ""), agg)
        if _gen != getattr(app, "_reg_stories_gen", _gen):
            return                      # selection changed mid-fetch -> drop results
        # Resolve each story's parent → Feature WHILE we're still loading (covered by
        # the "Loading stories…" wait) and tag the stories. This warms the feature
        # caches so a later Generate is fast and the plan groups by feature
        # immediately — with NO separate background pass churning afterwards (that
        # lingering pass is what used to freeze the table's collapse/paging).
        _resolve_reg_features(app, agg, _gen)
        if _gen != getattr(app, "_reg_stories_gen", _gen):
            return
        app._reg_plan_stories = agg
        app._reg_stories_loading = False
        _repaint_unless_open(app, "_reg_plan_open", "_sync_reg_story_cell")
    threading.Thread(target=_work, daemon=True).start()


def _reload_auto_plan_stories(app):
    """Twin of _reload_plan_stories for the Automation screen's own plan/story
    selection. Deliberately skips _resolve_reg_features — Automation doesn't
    group by Feature, so that extra Azure round-trip would be pure overhead
    here. Shares app._reg_plan_cache (keyed by plan id) so picking the same
    plan on both screens doesn't re-fetch it twice."""
    if not (app.connected and app.project):
        return
    plans = list(app._auto_plans_selected or [])
    app._auto_stories_gen = getattr(app, "_auto_stories_gen", 0) + 1
    _gen = app._auto_stories_gen
    if not plans:
        app._auto_plan_stories = []
        app._auto_stories_loading = False
        _repaint_unless_open(app, "_auto_plan_open")
        return
    app._auto_stories_loading = True
    _repaint_unless_open(app, "_auto_plan_open")

    def _work():
        import concurrent.futures as _cf_reload

        _pcache = getattr(app, "_reg_plan_cache", None)
        if _pcache is None:
            _pcache = app._reg_plan_cache = {}

        def _fetch_one_plan(p):
            pid = p["id"]
            hit = _pcache.get(pid)
            if hit is not None:
                return pid, hit[0], hit[1]
            # Sprint label: only Azure (and the Azure→TestRail hybrid, whose
            # stories still come from Azure) has a plan endpoint carrying the
            # iteration. Other backends fall back to the label the adapter
            # already supplied on the plan dict, instead of this UI layer
            # building a dev.azure.com URL that would 404 on them.
            if backend_setup.reads_stories_from_azure(getattr(app, "creds", {}) or {}):
                try:
                    pj = E._azure_get(f"https://dev.azure.com/{E.AZURE_ORG}/{app.project}"
                                      f"/_apis/testplan/plans/{p['id']}?api-version=7.0")
                    itr = pj.get("iteration") or ""
                    sprint = _sprint_num(itr) or _sprint_num(p.get("name", "")) \
                        or itr.split("\\")[-1]
                except Exception:
                    sprint = p.get("sprint", "")
            else:
                sprint = p.get("sprint", "") or _sprint_num(p.get("name", "")) or ""
            try:
                stories = backend_setup.fetch_stories_for_plan(app, p["id"])
            except Exception:
                stories = []
            _pcache[pid] = (sprint, stories)
            return pid, sprint, stories

        agg, seen = [], set()
        with _cf_reload.ThreadPoolExecutor(max_workers=min(8, len(plans))) as ex:
            plan_results = list(ex.map(_fetch_one_plan, plans))

        plan_sprint = {pid: sprint for pid, sprint, _ in plan_results}
        for p in plans:
            p["sprint"] = plan_sprint.get(p["id"], p.get("sprint", ""))

        for pid, sprint, stories in plan_results:
            for s in stories:
                key = s["id"]
                if key in seen:
                    continue
                seen.add(key)
                agg.append({"id": s["id"], "title": s.get("title", ""),
                            "sprint": sprint or _sprint_num(s.get("sprint", "")),
                            "plan_id": pid})
        E.sort_stories_by_board(getattr(app, "project", ""), agg)
        if _gen != getattr(app, "_auto_stories_gen", _gen):
            return
        app._auto_plan_stories = agg
        app._auto_stories_loading = False
        _repaint_unless_open(app, "_auto_plan_open")
    threading.Thread(target=_work, daemon=True).start()


def automation_source_card(app):
    """'Source & stories' card for the Automation screen — its own multi-plan +
    story checkbox-multiselect, independent of Setup's plan_id/story_ids, so
    Automation can be unlocked by connection+project alone. Mirrors Regression
    Plan's Card 1 (regression.screen) but writes to _auto_-prefixed state."""
    _auto_init(app)
    # automation_source_card can be the FIRST thing that touches the shared
    # _reg_plans_loading/_plans-loading state (e.g. the user opens Automation
    # before ever visiting Regression Plan this session) — _init(app) is what
    # normally seeds those attrs, but it only runs from regression.screen().
    # Without this, _reg_plans_loading doesn't exist yet and the lazy-load
    # check below raises AttributeError. _init is idempotent (hasattr-guarded)
    # so calling it here is safe even after regression.screen() already has.
    _init(app)
    from main import card, sec_head, field_label

    # lazy-load the project's test plans, same trigger as Regression Plan's
    if (app.connected and not app._reg_plans_loading
            and getattr(app, "_reg_plans_for", None) != app.project):
        app._reg_plans_loading = True
        app._reg_plans_for = app.project

        def _lp():
            try:
                app._load_plans()
            except Exception:
                pass
            app._reg_plans_loading = False
            app.ui_safe(app.render)
        threading.Thread(target=_lp, daemon=True).start()

    def _toggle_plan(key, checked):
        pid = int(key)
        ids = [p["id"] for p in app._auto_plans_selected]
        if checked and pid not in ids:
            name = next((p["name"] for p in (app._plans or []) if p["id"] == pid), str(pid))
            app._auto_plans_selected.append({"id": pid, "name": name})
        elif not checked:
            app._auto_plans_selected = [p for p in app._auto_plans_selected if p["id"] != pid]
            app._auto_selected = [s for s in app._auto_selected if s.get("plan_id") != pid]
        if app._auto_plans_selected:
            app._auto_plan_invalid = False
        _reload_auto_plan_stories(app)

    def _all_plans(checked):
        app._auto_plans_selected = ([{"id": p["id"], "name": p["name"]}
                                    for p in (app._plans or [])] if checked else [])
        if not checked:
            app._auto_selected = []
        if app._auto_plans_selected:
            app._auto_plan_invalid = False
        _reload_auto_plan_stories(app)

    def _open_plans():
        was = app._auto_plan_open
        app._auto_plan_open = not was
        app._auto_story_open = False
        if was and not app._auto_plan_open:
            app._flush_deferred_render()

    plan_picker = (
        _loading_field(strings.t("reg_loading_test_plans"))
        if app._reg_plans_loading else
        _checkbox_multiselect(
            [(str(p["id"]), f"[{p['id']}] {p['name']}") for p in (app._plans or [])],
            [str(p["id"]) for p in app._auto_plans_selected],
            _toggle_plan, _all_plans, is_open=app._auto_plan_open, on_open=_open_plans,
            placeholder=strings.t("reg_select_test_plans"), height=200,
            empty=strings.t("reg_no_test_plans"),
            page=app.page, app=app, sync_key="auto_plans",
            invalid=getattr(app, "_auto_plan_invalid", False)))

    def _toggle_story(key, checked):
        # `key` is str(s["id"]); recover the story's REAL id so its type is
        # preserved (int work-item id on Azure, string issue KEY on Jira/Xray).
        # int(key) threw on a Jira key, so Automation story selection never
        # registered on non-Azure backends (see ADR-001 / _sid). Matches
        # _all_stories, which appends s["id"] verbatim.
        src = next((s for s in app._auto_plan_stories if str(s["id"]) == key), None)
        sid = src["id"] if src else key
        ids = [s["id"] for s in app._auto_selected]
        if checked and sid not in ids:
            if src:
                app._auto_selected.append({"id": sid, "title": src.get("title", ""),
                                           "plan_id": src.get("plan_id")})
        elif not checked:
            app._auto_selected = [s for s in app._auto_selected if str(s["id"]) != key]
        if app._auto_selected:
            app._auto_story_invalid = False
        _fn = getattr(app, "_auto_refresh_story_ext", None)
        if callable(_fn):
            _fn()

    def _all_stories(checked):
        if checked:
            have = {s["id"] for s in app._auto_selected}
            for s in app._auto_plan_stories:
                if s["id"] not in have:
                    app._auto_selected.append({"id": s["id"], "title": s.get("title", ""),
                                               "plan_id": s.get("plan_id")})
        else:
            app._auto_selected = []
        if app._auto_selected:
            app._auto_story_invalid = False
        _fn = getattr(app, "_auto_refresh_story_ext", None)
        if callable(_fn):
            _fn()

    def _open_stories():
        app._auto_story_open = not app._auto_story_open
        app._auto_plan_open = False

    _have_plans = bool(app._auto_plans_selected)

    def _disabled_field(text):
        return ft.Container(
            ft.Row([ft.Text(text, size=13, color=T.INK_3, expand=True),
                    ft.Icon(ft.Icons.KEYBOARD_ARROW_DOWN, size=20, color=T.INK_3)],
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.symmetric(vertical=12, horizontal=12),
            bgcolor=T.CARD, border=ft.Border.all(1, T.BORDER), border_radius=T.R)

    if app._auto_stories_loading:
        story_picker = _loading_field(strings.t("reg_loading_stories"))
    elif not _have_plans:
        story_picker = _disabled_field(strings.t("reg_select_plan_first"))
    else:
        story_picker = _checkbox_multiselect(
            [(str(s["id"]),
              (f"[{s['sprint']}] " if s.get("sprint") else "")
              + f"[{s['id']}] {(s['title'] or '')[:60]}")
             for s in app._auto_plan_stories],
            [str(s["id"]) for s in app._auto_selected],
            _toggle_story, _all_stories, is_open=app._auto_story_open, on_open=_open_stories,
            placeholder=strings.t("reg_select_stories"), height=260,
            empty=strings.t("reg_no_stories_plans"),
            page=app.page, app=app, sync_key="auto_stories",
            invalid=getattr(app, "_auto_story_invalid", False))

    def _chip(label, on_close):
        return ft.Container(
            ft.Row([ft.Text(label, size=12, weight=ft.FontWeight.BOLD,
                            color=T.VIOLET_INK, font_family=T.F_MONO),
                    ft.GestureDetector(
                        content=ft.Icon(ft.Icons.CLOSE, size=12, color=T.VIOLET_INK),
                        on_tap=on_close, mouse_cursor=ft.MouseCursor.CLICK)],
                   spacing=5, tight=True),
            padding=ft.Padding.only(left=10, right=7, top=5, bottom=5),
            bgcolor=T.VIOLET_SOFT, border_radius=T.R_SM,
            border=ft.Border.all(1, "#D9D2FF"),
            on_hover=_chip_hover, animate_scale=120)

    def _plan_chip_label(p):
        return (_sprint_num(p.get("sprint") or "") or _sprint_num(p.get("name") or "")
                or (p.get("sprint") or "").strip() or f"[{p['id']}]")

    def _remove_plan(pid):
        app._auto_plans_selected = [p for p in app._auto_plans_selected if p["id"] != pid]
        app._auto_selected = [s for s in app._auto_selected if s.get("plan_id") != pid]
        if app._auto_plans_selected:
            app._auto_plan_invalid = False
        _sync = (getattr(app, "_dd_syncers", {}) or {}).get("auto_plans")
        if _sync:
            try:
                _sync([str(p["id"]) for p in app._auto_plans_selected])
            except Exception:
                pass
        _reload_auto_plan_stories(app)
        app.render()

    _plan_chip_list = [_chip(_plan_chip_label(p), (lambda e, x=p["id"]: _remove_plan(x)))
                       for p in app._auto_plans_selected]
    if len(_plan_chip_list) > 1:
        _plan_chip_list.append(_clear_chip(lambda e: (_all_plans(False), app.render())))
    plan_chips = ft.Row(_plan_chip_list, wrap=True, spacing=6, run_spacing=6)

    _STORY_CHIP_CAP = 40

    def _remove_story(sid):
        app._auto_selected = [s for s in app._auto_selected if s["id"] != sid]
        _sync = (getattr(app, "_dd_syncers", {}) or {}).get("auto_stories")
        if _sync:
            try:
                _sync([str(s["id"]) for s in app._auto_selected])
                _refresh_story_externals()
            except Exception:
                app.render()
        else:
            app.render()

    def _clear_stories(e=None):
        app._auto_selected = []
        app.render()

    def _story_chip_controls():
        sel = app._auto_selected
        ctrls = [_chip(str(s["id"]), (lambda e, x=s["id"]: _remove_story(x)))
                 for s in sel[:_STORY_CHIP_CAP]]
        if len(sel) > _STORY_CHIP_CAP:
            ctrls.append(ft.Container(
                ft.Text(strings.t("reg_more_count", n=len(sel) - _STORY_CHIP_CAP), size=12,
                        weight=ft.FontWeight.BOLD, color=T.INK_3),
                padding=ft.Padding.only(left=10, right=10, top=5, bottom=5),
                bgcolor=T.CARD_2, border_radius=T.R_SM))
        if len(sel) > 1:
            ctrls.append(_clear_chip(_clear_stories))
        return ctrls

    story_chips = ft.Row(_story_chip_controls(), wrap=True, spacing=6, run_spacing=6)
    story_chips_wrap = ft.Container(story_chips, padding=ft.Padding.only(top=10),
                                    visible=bool(app._auto_selected))
    story_count_text = ft.Text(strings.t("reg_stories_selected", n=len(app._auto_selected)), size=11,
                               color=T.INK_3, weight=ft.FontWeight.BOLD)

    def _refresh_story_externals():
        try:
            story_chips.controls = _story_chip_controls()
            story_chips_wrap.visible = bool(app._auto_selected)
            story_count_text.value = strings.t("reg_stories_selected", n=len(app._auto_selected))
            story_chips.update(); story_chips_wrap.update(); story_count_text.update()
        except Exception:
            try:
                app.render()
            except Exception:
                pass
        _refresh = getattr(app, "_auto_refresh_gen_btn", None)
        if callable(_refresh):
            _refresh()
    app._auto_refresh_story_ext = _refresh_story_externals

    return card(ft.Column([
        sec_head("A", strings.t("reg_source_stories")),
        ft.Container(height=10),
        ft.Column([field_label(strings.t("reg_test_plans"), req=True), plan_picker], spacing=6),
        ft.Container(plan_chips, padding=ft.Padding.only(top=10),
                     visible=bool(app._auto_plans_selected)),
        ft.Text(strings.t("reg_plans_selected", n=len(app._auto_plans_selected)), size=11,
                color=T.INK_3, weight=ft.FontWeight.BOLD,
                visible=bool(app._auto_plans_selected)),
        ft.Container(height=14),
        ft.Column([field_label(strings.t("reg_stories"), req=True), story_picker], spacing=6),
        story_chips_wrap,
        story_count_text,
    ], spacing=0))


# ═══════════════════════════════════════════════════════════════════════════════
#  SPRINT REPORT (mode = "create") — a regression-style report built from a sprint
#  and its user stories, with a random (editable) per-story estimate and a random
#  (editable) assignment. Nothing is written to Azure here.
# ═══════════════════════════════════════════════════════════════════════════════
def _cp_is_sprint(it):
    """Keep only iteration nodes that look like a sprint (have 'Sprint N')."""
    return bool(_sprint_num(it.get("name", "")) or _sprint_num(it.get("path", "")))


def _cp_load_iterations(app):
    if not (app.connected and app.project):
        return                      # no connection → don't fetch (read-only viewers)
    # Key on the project: an EMPTY result must count as "loaded", or the old
    # `if app._cp_iterations` guard (falsy for []) re-loads + full-renders on every
    # pass → the perpetual "loading sprints" + nav-flashing loop.
    if app._cp_iter_loading or getattr(app, "_cp_iter_for", None) == app.project:
        return
    app._cp_iter_loading = True
    _proj = app.project
    app._cp_iter_for = _proj

    def _work():
        try:
            its = backend_setup.fetch_sprints(app, _proj) or []
        except Exception:
            its = []
        if any(it.get("label") for it in its):
            # Jira (non-Azure): every row is a real sprint with its full name,
            # already ordered active → future → closed. Filtering on "Sprint N"
            # and re-sorting by that number is Azure-only.
            sprints = list(its)
        else:
            sprints = [it for it in its if _cp_is_sprint(it)] or its
            # Ascending by sprint number (Sprint 0, 1, 2, …) so Sprint 0 reads first
            # instead of being stranded at the end; un-numbered iterations sort last.
            sprints.sort(key=lambda it: (_sprint_sort_key(it) < 0, _sprint_sort_key(it)))
        app._cp_iter_loading = False
        if app.project != _proj:      # project changed mid-load → drop stale result
            app._cp_iter_for = None
            return
        app._cp_iterations = sprints
        app.ui_safe(app.render)
    threading.Thread(target=_work, daemon=True).start()


def _sprint_sort_key(it):
    m = re.search(r"\d+", _sprint_num(it.get("name", "")) or _sprint_num(it.get("path", "")))
    return int(m.group(0)) if m else -1


def _checkbox_multiselect(options, selected, on_toggle, on_all, *, is_open, on_open,
                          placeholder="Select…", height=240, empty="No options.",
                          page=None, app=None, invalid=False, sync_key=None,
                          disabled=False, searchable=True):
    """Collapsible checkbox multiselect.

    When page= is supplied every interaction (open/close AND checkbox tick) is
    handled fully IN-PLACE via control mutation + page.update().  render() is
    never called from inside this component so the scroll position never jumps.

    Callers must NOT call render() inside on_toggle / on_all / on_open when
    page= is provided -- they should only mutate app state.  The component keeps
    its own mutable sel set and syncs all visible refs itself.

    When app= is also supplied the component registers a close() callable in
    app._dd_closers so _close_dropdowns can close it in-place on click-away.
    """
    # mutable state owned by this widget instance
    sel = set(selected or [])
    keys = [k for k, _ in options]
    labels_by_key = {k: (lbl or "") for k, lbl in options}
    _show_search = bool(searchable) and len(options) > 6

    def _maybe_disable(ctrl):
        # Grey-out + block interaction when the picker isn't usable yet
        # (e.g. Setup stories before a test plan is chosen).
        if disabled:
            return ft.Container(ctrl, disabled=True, opacity=0.55)
        return ctrl

    def _all_on():
        return bool(keys) and all(k in sel for k in keys)

    # refs we need to mutate on tick / open
    field_label_ref = ft.Text(
        (f"{len(sel)} selected" if sel else placeholder),
        size=13, color=(T.INK if sel else T.INK_3), expand=True)
    arrow_icon = ft.Icon(
        ft.Icons.KEYBOARD_ARROW_UP if is_open else ft.Icons.KEYBOARD_ARROW_DOWN,
        size=20, color=T.INK_3)
    select_all_cb = ft.Checkbox(value=_all_on())
    count_text = ft.Text(f"{len(sel)} selected", size=11.5, color=T.INK_3,
                         weight=ft.FontWeight.BOLD)

    # per-row checkbox refs keyed by option key
    row_cbs = {}
    row_conts = {}   # per-row container refs (for type-to-filter show/hide)

    def _refresh_header():
        n = len(sel)
        field_label_ref.value = f"{n} selected" if sel else placeholder
        field_label_ref.color = T.INK if sel else T.INK_3
        count_text.value = f"{n} selected"
        select_all_cb.value = _all_on()

    def _do_toggle(kk, checked):
        if checked:
            sel.add(kk)
        else:
            sel.discard(kk)
        for k2, cb in row_cbs.items():
            if k2 != kk:
                cb.value = (k2 in sel)
        _refresh_header()
        try:
            on_toggle(kk, checked)
        except Exception:
            pass
        if page is not None:
            try:
                page.update()
            except Exception:
                pass

    def _do_all(checked):
        if checked:
            sel.update(keys)
        else:
            sel.clear()
        for k2, cb in row_cbs.items():
            cb.value = (k2 in sel)
        _refresh_header()
        try:
            on_all(checked)
        except Exception:
            pass
        if page is not None:
            try:
                page.update()
            except Exception:
                pass

    select_all_cb.on_change = lambda e: _do_all(e.control.value)

    # ── Panel rows are built LAZILY ──────────────────────────────────────────
    # Building one live control-set (Container+Row+Checkbox+Text) per option for
    # every story is the single most expensive thing a full render() does: a plan
    # with hundreds of stories yields thousands of controls that Flet must diff
    # and ship to the client on EVERY render — even while the dropdown is
    # collapsed, because visible=is_open only HIDES the wrapper, it does not skip
    # building it. That full rebuild is what freezes the UI right after "Generate"
    # (generation completes -> app.render() -> the whole hidden picker is rebuilt
    # and Flutter re-lays-out thousands of off-screen controls, so collapse / next
    # / prev / export / email / nav all stop responding until it settles).
    # Fix: when the panel is closed we build nothing; the rows are materialised
    # the first time the panel is actually opened.
    body = ft.Column([], spacing=0, scroll=ft.ScrollMode.AUTO)
    body_holder = ft.Container(body, height=64,
                               padding=ft.Padding.symmetric(vertical=4),
                               border=ft.Border.all(1, T.BORDER),
                               border_radius=ft.BorderRadius.only(
                                   bottom_left=T.R, bottom_right=T.R))
    _built = {"done": False}

    def _ensure_built():
        if _built["done"]:
            return
        _built["done"] = True
        row_cbs.clear()
        row_conts.clear()
        rows = []
        for k, label in options:
            cb = ft.Checkbox(value=(k in sel),
                             on_change=(lambda e, kk=k: _do_toggle(kk, e.control.value)))
            row_cbs[k] = cb
            cont = ft.Container(
                ft.Row([cb, ft.Text(label, size=12.5, color=T.INK, expand=True,
                                    no_wrap=False)],
                       spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.only(left=10, right=10, top=2, bottom=2))
            row_conts[k] = cont
            rows.append(cont)
        if rows:
            body.controls = rows
            body_holder.height = min(height, max(40, len(rows) * 34 + 8))
        else:
            body.controls = [ft.Container(ft.Text(empty, size=12, color=T.INK_3),
                                          padding=14, alignment=ft.Alignment.CENTER)]
            body_holder.height = 64
        _apply_filter()   # honor any text already typed into the search box

    def _apply_filter(e=None):
        if not _show_search:
            return
        q = (search_tf.value or "").strip().lower()
        shown = 0
        for k, cont in row_conts.items():
            vis = (q in labels_by_key.get(k, "").lower()) if q else True
            cont.visible = vis
            shown += 1 if vis else 0
        no_match.visible = bool(q) and shown == 0
        try:
            body.update(); no_match.update()
        except Exception:
            pass

    search_tf = ft.TextField(
        hint_text=strings.t("reg_search"), text_size=12.5, dense=True,
        prefix_icon=ft.Icons.SEARCH,
        border_color=T.BORDER, focused_border_color=T.VIOLET, border_radius=T.R_SM,
        content_padding=ft.Padding.symmetric(vertical=6, horizontal=8),
        on_change=_apply_filter)
    no_match = ft.Container(ft.Text(strings.t("reg_no_matches"), size=12, color=T.INK_3),
                            padding=10, visible=False)

    head = ft.Container(
        ft.Row([select_all_cb,
                ft.Text(strings.t("reg_select_all"), size=12.5, weight=ft.FontWeight.BOLD, color=T.INK),
                ft.Container(expand=True),
                count_text],
               spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(vertical=8, horizontal=10), bgcolor=T.CARD_2,
        border_radius=ft.BorderRadius.only(top_left=T.R, top_right=T.R))

    search_row = ft.Container(hover_field(search_tf),
                              padding=ft.Padding.only(left=8, right=8, top=6, bottom=2),
                              visible=_show_search)
    panel_body = ft.Column([head, search_row, body_holder, no_match], spacing=0)
    panel_wrap = ft.Container(panel_body, padding=ft.Padding.only(top=6),
                              visible=is_open)

    # If the panel is persisted-open across this render, build now so the rows
    # are present on first paint.
    if is_open:
        _ensure_built()

    def _do_open(e):
        new_open = not panel_wrap.visible
        if new_open:
            _ensure_built()   # materialise rows lazily on first open
        panel_wrap.visible = new_open
        arrow_icon.name = (ft.Icons.KEYBOARD_ARROW_UP if new_open
                           else ft.Icons.KEYBOARD_ARROW_DOWN)
        field_container.border = ft.Border.all(
            1, T.VIOLET if new_open else (T.RED if invalid else T.BORDER))
        try:
            on_open()
        except Exception:
            pass
        if page is not None:
            try:
                page.update()
            except Exception:
                pass

    # Register a close() callable so _close_dropdowns can close this in-place.
    def _close_this():
        if panel_wrap.visible:
            panel_wrap.visible = False
            arrow_icon.name = ft.Icons.KEYBOARD_ARROW_DOWN
            field_container.border = ft.Border.all(1, T.RED if invalid else T.BORDER)
            try:
                on_open()   # sync the flag
            except Exception:
                pass
            return True
        return False

    if app is not None:
        try:
            app._dd_closers.append(_close_this)
        except Exception:
            pass

    # External in-place sync: when a chip is removed elsewhere, the caller calls
    # this with the authoritative selection so the dropdown's checkboxes + header
    # untick in place (no full render, and correct even while the panel is open).
    if app is not None and sync_key is not None:
        def _sync_selected(new_keys):
            new = {str(k) for k in (new_keys or [])}
            sel.clear()
            sel.update(new)
            for _k2, _cb in row_cbs.items():
                _cb.value = (_k2 in sel)
            _refresh_header()
            if page is not None:
                try:
                    page.update()
                except Exception:
                    pass
        try:
            app._dd_syncers[sync_key] = _sync_selected
        except Exception:
            pass

    field_container = ft.Container(
        ft.Row([field_label_ref, arrow_icon],
               vertical_alignment=ft.CrossAxisAlignment.CENTER),
        on_click=_do_open if page is not None else (lambda e: on_open()),
        padding=ft.Padding.symmetric(vertical=12, horizontal=12),
        bgcolor=T.CARD,
        border=ft.Border.all(
            1, T.VIOLET if is_open else (T.RED if invalid else T.BORDER)),
        border_radius=T.R)

    # Hover affordance (matches ui.hover_field): tint the closed trigger's
    # border violet on hover. No native TextField/Dropdown backs this control
    # (it's a plain Container), so the tint is applied directly here instead of
    # via hover_field(); skipped while open (already violet) or disabled.
    if not disabled:
        def _field_hover(e):
            try:
                if panel_wrap.visible:
                    return
                hovering = e.data in (True, "true", "True")
                field_container.border = ft.Border.all(
                    1, T.VIOLET if hovering else (T.RED if invalid else T.BORDER))
                field_container.update()
            except Exception:
                pass
        field_container.on_hover = _field_hover

    # legacy path (no page=)
    if page is None:
        if not is_open:
            return _maybe_disable(field_container)
        return _maybe_disable(ft.Column([field_container,
                          ft.Container(panel_body, padding=ft.Padding.only(top=6))],
                         spacing=0))

    # in-place path
    return _maybe_disable(ft.Column([field_container, panel_wrap], spacing=0))


# Addresses typed into a recipient picker by hand, newest first, kept in the
# signed-in user's saved settings so they're one tick away next time (also
# when the project's member directory isn't loaded / not connected).
_RECENT_EMAILS_KEY = "email_recent"
_RECENT_EMAILS_MAX = 20


def _recent_emails(app):
    creds = getattr(app, "creds", None)
    lst = creds.get(_RECENT_EMAILS_KEY) if isinstance(creds, dict) else None
    if not isinstance(lst, list):
        return []
    return [x.strip() for x in lst if isinstance(x, str) and x.strip()]


def _remember_email(app, email):
    creds = getattr(app, "creds", None)
    if not isinstance(creds, dict) or not email:
        return
    rest = [x for x in _recent_emails(app) if x.lower() != email.lower()]
    new = ([email] + rest)[:_RECENT_EMAILS_MAX]
    if new == _recent_emails(app):
        return
    creds[_RECENT_EMAILS_KEY] = new
    try:
        import store
        store.save(creds)
    except Exception:
        pass


def flush_typed_emails(app, sync_key=None):
    """Add an address still sitting in a recipients field (typed, no Enter) to
    its list - and remember it - before a send reads the list. sync_key picks
    one picker; None flushes every picker on screen."""
    flushers = getattr(app, "_email_flushers", None) or {}
    for key, fn in list(flushers.items()):
        if sync_key is None or key == sync_key:
            try:
                fn()
            except Exception:
                pass


def email_recipient_picker(app, state_key, *, is_open_key, sync_key, height=260,
                           trailing=None, on_change=None):
    """Email recipient picker. When the project's members finish loading in
    the background, ONLY this picker is rebuilt — it used to call
    app.render(), which redrew the whole screen a second or two after Connect
    (Setup's picker loads members right after connecting). The same Column is
    returned as before; a reload swaps its children in place."""
    col = [None]

    def _build():
        return _email_recipient_picker_body(
            app, state_key, is_open_key=is_open_key, sync_key=sync_key,
            height=height, trailing=trailing, on_change=on_change,
            on_members_loaded=_members_loaded)

    def _members_loaded():
        try:
            col[0].controls = _build().controls
            col[0].update()
        except Exception:
            app.render()     # picker no longer mounted: previous behaviour
    col[0] = _build()
    return col[0]


def _email_recipient_picker_body(app, state_key, *, is_open_key, sync_key, height=260,
                                 trailing=None, on_change=None, on_members_loaded=None):
    """Searchable multiselect for email recipients — same search + multiselect
    pattern as the stories/plans/sprints pickers above (_checkbox_multiselect),
    sourced from the Azure DevOps project's team members, PLUS a small field to
    type any custom email (e.g. a shared distro list) that isn't in the
    directory. Selected recipients render as removable chips, each showing the
    person's name with a tooltip of the actual email address.

    state_key   — attr name on `app` holding the CSV string of selected emails
                  (e.g. "emails", "_cp_email_to", "_reg_email_to"). Kept as the
                  single source of truth so the existing send logic (which
                  re.split()s that CSV string) needs no changes.
    is_open_key — attr name on `app` holding this picker's open/closed bool.
    sync_key    — unique key for app._dd_syncers / app._dd_closers (must not
                  collide with any other picker's sync_key on the same screen).
    trailing    — optional control (typically the strings.t("reg_send")/"Email" button) placed
                  BESIDE the picker's trigger field instead of the caller
                  stacking it on its own line below. The trigger collapses to a
                  single field-height row when closed, so this pairs cleanly
                  the same way a TextField + button sit side by side elsewhere
                  (e.g. the Sprint Summary dialog's email row); the custom-email
                  field and recipient chips still render on their own lines
                  underneath, and the dropdown panel still opens below the
                  trigger without disturbing the button's position.
    """
    def _get_list():
        raw = getattr(app, state_key, "") or ""
        return [x.strip() for x in re.split(r"[,\s;]+", raw) if x.strip()]

    def _set_list(lst):
        before = {x.lower() for x in _get_list()}
        setattr(app, state_key, ", ".join(lst))
        # Every address used here is offered again next time (also people
        # picked from the directory: it isn't loaded when not connected).
        for em in lst:
            if em.lower() not in before and "@" in em:
                _remember_email(app, em)
        # Notify the caller so it can refresh a dependent summary in place
        # (e.g. Setup's "THIS RUN → Email" recipient count).
        if on_change:
            try:
                on_change()
            except Exception:
                pass

    # Member directory — cached on the app instance, KEYED BY PROJECT so every
    # picker shares one fetch, and switching projects re-fetches the new project's
    # members (the old guard only re-fetched while the cache was None, so changing
    # project kept showing the first project's people — reported live).
    if (app.project and not getattr(app, "_members_loading", False)
            and (getattr(app, "_members_cache", None) is None
                 or getattr(app, "_members_cache_project", None) != app.project)):
        app._members_loading = True
        _proj_for_members = app.project

        def _load_members(_proj=_proj_for_members):
            try:
                mem = backend_setup.fetch_project_members(app, _proj)
            except Exception as _ex:
                # Was a silent `mem = []`, which then LATCHED: the retry guard
                # above only re-fetches while _members_cache is None, so one
                # failed load left the picker permanently empty for the session.
                try:
                    import diag_log
                    diag_log.log("regression._load_members", _ex)
                except Exception:
                    pass
                mem = []
            app._members_cache = mem
            app._members_cache_project = _proj
            app._members_loading = False
            app.ui_safe(on_members_loaded if callable(on_members_loaded) else app.render)
        threading.Thread(target=_load_members, daemon=True).start()

    members = getattr(app, "_members_cache", None) or []
    directory = {m["email"].lower() for m in members}
    # Emails you typed before, offered under the directory members.
    recent = [em for em in _recent_emails(app) if em.lower() not in directory]
    member_emails = directory | {em.lower() for em in recent}
    by_email = {m["email"].lower(): m["name"] for m in members}
    options = [(m["email"], m["name"]) for m in members] + [
        (em, em + "  \u00b7  " + strings.t("reg_email_recent")) for em in recent]

    sel_list = _get_list()
    sel_member_keys = [em for em in sel_list if em.lower() in member_emails]

    chip_row = ft.Row([], wrap=True, spacing=6, run_spacing=6)
    chip_wrap = ft.Container(chip_row, padding=ft.Padding.only(top=8),
                             visible=bool(sel_list))

    def _remove(email):
        cur = [x for x in _get_list() if x.lower() != email.lower()]
        _set_list(cur)
        _rebuild_chips()

    def _clear_all(e=None):
        _set_list([])
        _rebuild_chips()

    def _rebuild_chips():
        cur = _get_list()
        chips = []
        for em in cur:
            label = by_email.get(em.lower(), em)
            chips.append(ft.Container(
                ft.Row([
                    ft.Text(label, size=12, weight=ft.FontWeight.BOLD,
                            color=T.VIOLET_INK, max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS),
                    ft.GestureDetector(
                        content=ft.Icon(ft.Icons.CLOSE, size=12, color=T.VIOLET_INK),
                        on_tap=lambda e, x=em: _remove(x),
                        mouse_cursor=ft.MouseCursor.CLICK),
                ], spacing=5, tight=True),
                padding=ft.Padding.only(left=10, right=7, top=5, bottom=5),
                bgcolor=T.VIOLET_SOFT, border_radius=T.R_SM,
                border=ft.Border.all(1, "#D9D2FF"), tooltip=em,
                on_hover=_chip_hover, animate_scale=120))
        if len(cur) > 1:
            chips.append(_clear_chip(_clear_all))
        chip_row.controls = chips
        chip_wrap.visible = bool(cur)
        # Keep the member checklist in sync when a member chip is removed
        # (unticks its checkbox) without touching custom (non-member) emails.
        _sync = (getattr(app, "_dd_syncers", {}) or {}).get(sync_key)
        if _sync:
            try:
                _sync([em for em in cur if em.lower() in member_emails])
            except Exception:
                pass
        try:
            chip_row.update(); chip_wrap.update()
        except Exception:
            pass

    def _toggle_member(email, checked):
        cur = _get_list()
        if checked:
            if not any(x.lower() == email.lower() for x in cur):
                cur.append(email)
        else:
            cur = [x for x in cur if x.lower() != email.lower()]
        _set_list(cur)
        _rebuild_chips()

    def _all_members(checked):
        cur = _get_list()
        if checked:
            for m in members:
                if not any(x.lower() == m["email"].lower() for x in cur):
                    cur.append(m["email"])
        else:
            cur = [x for x in cur if x.lower() not in member_emails]
        _set_list(cur)
        _rebuild_chips()

    def _open_picker():
        setattr(app, is_open_key, not getattr(app, is_open_key, False))

    _EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    def _add_custom(e=None, quiet=False):
        raw = (custom_tf.value or "").strip().strip(",;")
        if not raw:
            return
        if not _EMAIL_RE.match(raw):
            if quiet:
                return
            try:
                app._err(strings.t("reg_email_invalid", raw=raw[:40]))
            except Exception:
                pass
            return
        cur = _get_list()
        if not any(x.lower() == raw.lower() for x in cur):
            cur.append(raw)
            _set_list(cur)
        _remember_email(app, raw)
        custom_tf.value = ""
        _show_suggestions("")
        _rebuild_chips()
        try:
            custom_tf.update()
        except Exception:
            pass

    # Suggestions while typing: emails used before (and directory members)
    # whose address or name contains what was typed - one click adds it.
    suggest_col = ft.Column([], spacing=2, tight=True)
    suggest_wrap = ft.Container(suggest_col, visible=False, padding=ft.Padding.only(top=4),
                                border_radius=T.R_SM)

    def _pick_suggestion(email):
        cur = _get_list()
        if not any(x.lower() == email.lower() for x in cur):
            cur.append(email)
            _set_list(cur)
        custom_tf.value = ""
        _show_suggestions("")
        _rebuild_chips()
        try:
            custom_tf.update()
        except Exception:
            pass

    def _show_suggestions(text):
        q = (text or "").strip().lower()
        chosen = {x.lower() for x in _get_list()}
        pool = [(em, "") for em in _recent_emails(app)] + \
               [(m["email"], m.get("name") or "") for m in members]
        seen, rows = set(), []
        if q:
            for em, name in pool:
                k = em.lower()
                if k in seen or k in chosen or (q not in k and q not in name.lower()):
                    continue
                seen.add(k)
                rows.append(ft.Container(
                    ft.Row([ft.Icon(ft.Icons.HISTORY if not name else ft.Icons.PERSON_OUTLINE,
                                    size=14, color=T.INK_3),
                            ft.Text(em if not name else "%s  \u00b7  %s" % (name, em), size=12.5,
                                    color=T.INK, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                                    expand=True)], spacing=8),
                    padding=ft.Padding.symmetric(vertical=6, horizontal=10),
                    border_radius=T.R_SM, bgcolor=T.CARD_2, ink=True,
                    on_click=lambda e, x=em: _pick_suggestion(x)))
                if len(rows) >= 5:
                    break
        suggest_col.controls = rows
        suggest_wrap.visible = bool(rows)
        try:
            suggest_wrap.update()
        except Exception:
            pass

    loading = getattr(app, "_members_loading", False)
    picker = _checkbox_multiselect(
        options, sel_member_keys, _toggle_member, _all_members,
        is_open=getattr(app, is_open_key, False), on_open=_open_picker,
        placeholder=(strings.t("reg_loading_members") if loading
                     else strings.t("reg_select_recipients")),
        height=height, empty=strings.t("reg_no_members"),
        page=app.page, app=app, sync_key=sync_key, disabled=loading)

    custom_tf = ft.TextField(
        hint_text=strings.t("reg_email_hint"),
        text_size=12.5, dense=True, border_color=T.BORDER,
        focused_border_color=T.VIOLET, border_radius=T.R_SM,
        content_padding=ft.Padding.symmetric(vertical=8, horizontal=10),
        on_submit=_add_custom,
        on_change=lambda e: _show_suggestions(custom_tf.value),
        # A typed address used to count only after Enter — typing it and
        # pressing Generate/Send silently sent nothing. Leaving the field
        # (or the run starting, via the flusher below) now adds it too.
        on_blur=lambda e: _add_custom(quiet=True))
    _flushers = getattr(app, "_email_flushers", None)
    if not isinstance(_flushers, dict):
        _flushers = {}
        app._email_flushers = _flushers
    _flushers[sync_key] = lambda: _add_custom(quiet=True)

    _rebuild_chips()   # populate initial chip state
    # trailing (the Email/Send button) sits beside the picker at its own
    # intrinsic width — fine on desktop, but on a ~390px phone dialog it
    # left the picker's Container(expand=True) so little remaining space
    # that its "N selected" trigger text wrapped to one character per line
    # (confirmed live in the Sprint Summary dialog). Stack instead of
    # side-by-side on mobile, same pattern used elsewhere this session for
    # this exact squeeze.
    import platform_caps as _pc_erp
    if trailing is not None and _pc_erp.is_mobile():
        top = ft.Column([picker, trailing], spacing=8)
    elif trailing is not None:
        top = ft.Row([ft.Container(picker, expand=True), trailing], spacing=8,
                     vertical_alignment=ft.CrossAxisAlignment.START)
    else:
        top = picker
    return ft.Column([
        top,
        ft.Container(hover_field(custom_tf), padding=ft.Padding.only(top=8)),
        suggest_wrap,
        chip_wrap,
    ], spacing=0, tight=True)


def resource_name_picker(app, list_key, *, is_open_key, sync_key, height=220,
                         invalid=False, on_change=None):
    """Searchable multiselect for tester/resource names — same pattern as
    email_recipient_picker (and sourced from the SAME Azure DevOps project
    member directory), so 'Assign to Tester' gets a person's EXACT display
    name picked from the list instead of a free-typed guess that might not
    match the 'Assigned To Tester' field's allowed values. Each chip's
    tooltip shows the matched member's email for confidence. Still allows
    typing a custom name (Enter / paste comma-separated) for testers not in
    the directory / not tied to an Azure AD identity.

    list_key   — attr on `app` holding the plain list[str] of resource names
                 (e.g. "_cp_res_names"). Kept as the single source of truth
                 so existing calculate/assign logic needs no changes.
    on_change  — optional callable invoked after every mutation (add/remove/
                 toggle/select-all/clear), for the caller's own side effects
                 (e.g. resetting a "calculated" flag, enabling a button).
    """
    def _get_list():
        return list(getattr(app, list_key, None) or [])

    def _set_list(lst):
        setattr(app, list_key, lst)

    if (app.project and not getattr(app, "_members_loading", False)
            and (getattr(app, "_members_cache", None) is None
                 or getattr(app, "_members_cache_project", None) != app.project)):
        app._members_loading = True
        _proj_for_members = app.project

        def _load_members(_proj=_proj_for_members):
            try:
                mem = backend_setup.fetch_project_members(app, _proj)
            except Exception as _ex:
                # Was a silent `mem = []`, which then LATCHED: the retry guard
                # above only re-fetches while _members_cache is None, so one
                # failed load left the picker permanently empty for the session.
                try:
                    import diag_log
                    diag_log.log("regression._load_members", _ex)
                except Exception:
                    pass
                mem = []
            app._members_cache = mem
            app._members_cache_project = _proj
            app._members_loading = False
            app.ui_safe(app.render)
        threading.Thread(target=_load_members, daemon=True).start()

    members = getattr(app, "_members_cache", None) or []
    member_names = {m["name"] for m in members}
    by_name = {m["name"]: m["email"] for m in members}
    options = [(m["name"], m["name"]) for m in members]

    sel_list = _get_list()
    sel_member_keys = [n for n in sel_list if n in member_names]

    chip_row = ft.Row([], wrap=True, spacing=8, run_spacing=8)
    chip_wrap = ft.Container(chip_row, padding=ft.Padding.only(top=10),
                             visible=bool(sel_list))
    count_text = ft.Text(strings.t("reg_resource_count", n=len(sel_list)), size=11, color=T.INK_3,
                         weight=ft.FontWeight.BOLD, visible=bool(sel_list))

    def _rebuild_chips():
        cur = _get_list()
        chips = []
        for nm in cur:
            init, col = _av(nm)
            email = by_name.get(nm)
            chips.append(ft.Container(
                ft.Row([
                    ft.Container(ft.Text(init, size=10, weight=ft.FontWeight.BOLD,
                                         color="#FFFFFF"),
                                 width=20, height=20, bgcolor=col, border_radius=20,
                                 alignment=ft.Alignment.CENTER),
                    ft.Text(nm, size=12.5, weight=ft.FontWeight.BOLD, color=T.INK),
                    ft.GestureDetector(
                        content=ft.Icon(ft.Icons.CLOSE, size=12, color=T.INK_3),
                        on_tap=(lambda e, x=nm: _remove(x)),
                        mouse_cursor=ft.MouseCursor.CLICK)],
                       spacing=7, tight=True),
                padding=ft.Padding.only(left=5, right=9, top=4, bottom=4),
                bgcolor=T.CARD_2, border_radius=999, border=ft.Border.all(1, T.BORDER_2),
                tooltip=(email or strings.t("reg_not_in_member_list", store=backend_setup.story_store_label(app))),
                on_hover=_chip_hover, animate_scale=120))
        if len(cur) > 1:
            chips.append(_clear_chip(_clear_all))
        chip_row.controls = chips
        chip_wrap.visible = bool(cur)
        count_text.value = f"{len(cur)} resource(s)"
        count_text.visible = bool(cur)
        _sync = (getattr(app, "_dd_syncers", {}) or {}).get(sync_key)
        if _sync:
            try:
                _sync([n for n in cur if n in member_names])
            except Exception:
                pass
        try:
            chip_row.update(); chip_wrap.update(); count_text.update()
        except Exception:
            pass

    def _mutate(cur):
        _set_list(cur)
        _rebuild_chips()
        if on_change:
            try:
                on_change()
            except Exception:
                pass

    def _remove(nm):
        _mutate([x for x in _get_list() if x != nm])

    def _clear_all(e=None):
        _mutate([])

    def _toggle_member(name, checked):
        cur = _get_list()
        if checked:
            if name not in cur:
                cur.append(name)
        else:
            cur = [x for x in cur if x != name]
        _mutate(cur)

    def _all_members(checked):
        cur = _get_list()
        if checked:
            for m in members:
                if m["name"] not in cur:
                    cur.append(m["name"])
        else:
            cur = [x for x in cur if x not in member_names]
        _mutate(cur)

    def _open_picker():
        setattr(app, is_open_key, not getattr(app, is_open_key, False))

    def _add_custom(e=None):
        raw = (custom_tf.value or "")
        if not raw.strip():
            return
        cur = _get_list()
        for piece in re.split(r"[,\n]+", raw):
            nm = piece.strip()
            if nm and nm not in cur:
                cur.append(nm)
        custom_tf.value = ""
        _mutate(cur)
        try:
            custom_tf.update()
        except Exception:
            pass

    loading = getattr(app, "_members_loading", False)
    picker = _checkbox_multiselect(
        options, sel_member_keys, _toggle_member, _all_members,
        is_open=getattr(app, is_open_key, False), on_open=_open_picker,
        placeholder=(strings.t("reg_loading_members") if loading
                     else strings.t("reg_select_testers")),
        height=height, empty=strings.t("reg_no_members"),
        page=app.page, app=app, sync_key=sync_key, disabled=loading,
        invalid=invalid)

    custom_tf = ft.TextField(
        hint_text=strings.t("reg_tester_hint"),
        text_size=12.5, dense=True, border_color=T.BORDER,
        focused_border_color=T.VIOLET, border_radius=T.R_SM,
        content_padding=ft.Padding.symmetric(vertical=8, horizontal=10),
        on_submit=_add_custom, on_blur=_add_custom)

    _rebuild_chips()   # populate initial chip state
    return ft.Column([
        picker,
        ft.Container(hover_field(custom_tf), padding=ft.Padding.only(top=8)),
        chip_wrap,
        count_text,
    ], spacing=0, tight=True)


def _cp_load_stories(app):
    if not (app.connected and app.project):
        return                      # no connection → don't load/re-render (viewers)
    paths = list(app._cp_sprint_paths or [])
    # Cancellation token (see _reload_plan_stories): deselecting sprints aborts an
    # in-flight fetch instead of waiting for it to complete and repopulate.
    app._cp_stories_gen = getattr(app, "_cp_stories_gen", 0) + 1
    _gen = app._cp_stories_gen
    if not paths:
        app._cp_rows = []
        app._cp_all_rows = []
        app._cp_story_ids = []
        app._cp_stories_loading = False
        app._cp_enriching = False
        app._cp_ai_scored = None
        _repaint_unless_open(app, "_cp_sprint_open")
        return
    app._cp_stories_loading = True
    app._cp_ai_scored = None
    # Enrichment (Azure priority + content heuristic + the AI complexity call)
    # runs AFTER the story list loads and can take 20–30s. Estimates aren't
    # trustworthy until it finishes, so track it separately from
    # _cp_stories_loading (which clears the moment the list is usable): the plan
    # badges itself "provisional" and locks Export/Email while this is True.
    app._cp_enriching = True
    app._cp_ai_progress = None      # fresh count in the banner
    app._cp_rows = []
    app._cp_all_rows = []
    app._cp_story_ids = []
    app._cp_table_page = 0
    _repaint_unless_open(app, "_cp_sprint_open")

    def _work_inner():
        import concurrent.futures as _cf

        # Fetch every selected sprint's stories CONCURRENTLY. Sequentially this was
        # one blocking call per sprint, so 23 sprints kept "Loading stories…" up
        # (and the Generate button disabled) for the sum of all of them.
        # Keyed cache (PERF step 4): re-selecting a sprint reuses its stories
        # instead of re-hitting Azure. Cleared on user switch + "Clear caches".
        _scache = getattr(app, "_cp_sprint_story_cache", None)
        if _scache is None:
            _scache = app._cp_sprint_story_cache = {}

        def _one_sprint(path):
            hit = _scache.get(path)
            if hit is not None:
                return hit
            try:
                res = backend_setup.fetch_stories_in_sprint(app, path) or []
            except Exception:
                res = []
            _scache[path] = res
            return res

        agg, seen = [], set()
        with _perf(f"cp.fetch_stories ({len(paths)} sprints)"):
            with _cf.ThreadPoolExecutor(max_workers=min(8, len(paths) or 1)) as ex:
                for stories in ex.map(_one_sprint, paths):
                    for s in stories:
                        if s["id"] in seen:
                            continue
                        seen.add(s["id"])
                        agg.append({"id": s["id"], "title": s.get("title", ""),
                                    "hours": 0.0, "assignee": ""})
        if _gen != getattr(app, "_cp_stories_gen", _gen):
            return                      # sprint selection changed mid-fetch -> drop
        # Master list = every story in the picked sprint(s). The Stories
        # multiselect narrows it to a subset; default to ALL selected so the
        # plan behaves exactly as before unless the user deselects some. _cp_rows
        # holds the SAME dict objects (by reference) as the master, so the
        # enrichment below (priority/feature/work-units, which mutates `agg`)
        # still lands on the selected rows.
        E.sort_stories_by_board(getattr(app, "project", ""), agg)
        app._cp_all_rows = agg
        app._cp_story_ids = [r["id"] for r in agg]
        app._cp_rows = list(agg)
        # STORIES ARE NOW USABLE → stop the "Loading sprint stories…" spinner
        # here, not at the end of this function. Everything below is background
        # ENRICHMENT (Azure metadata, feature names, and an AI complexity call
        # that can run for a long time), and the Generate button is already
        # enabled off `_cp_rows` alone — so leaving the flag set until the end
        # meant the spinner stayed up while the user generated a plan and kept
        # claiming it was "Loading sprint stories from Azure DevOps…" underneath
        # the finished result (reported live as the spinner looking static after
        # the plan generated). The enrichment still finishes silently and
        # _cp_estimate_and_assign() below refreshes the estimates when it does.
        if _gen == getattr(app, "_cp_stories_gen", _gen):
            app._cp_stories_loading = False
            if getattr(app, "active", None) == "testplan":
                try:
                    _repaint_unless_open(app, "_cp_sprint_open")
                except Exception:
                    pass
        # Enrichment (Azure priority/state/feature + content heuristic + the AI
        # complexity call, now capped at 30s) lives in a shared helper so the
        # Regenerate button can re-run it over the already-loaded stories without
        # re-fetching the sprint. It also runs _cp_estimate_and_assign at the end.
        _cp_run_enrichment(app, _gen)
        # NOTE: the loading flag is cleared by _work's finally below, never here.

    def _work():
        """Wrapper that GUARANTEES the loading spinner clears.

        _work_inner has two mid-flight `return`s (superseded selection) and
        several unguarded calls — the concurrent fetch block and
        _cp_estimate_and_assign() sit outside its inner try. Any exception or
        early return there left _cp_stories_loading True forever, so the screen
        sat on "Loading sprint stories…" with no end (reported live) and the
        Generate button stayed disabled. A finally is the only construct that
        makes that outcome impossible."""
        try:
            _work_inner()
        except Exception as ex:
            try:
                import diag_log
                diag_log.log("regression.cp_load_stories", ex)
            except Exception:
                pass
        finally:
            # Only the CURRENT generation may clear the flag — a superseded
            # fetch must not switch off a spinner that a newer fetch now owns.
            if _gen == getattr(app, "_cp_stories_gen", _gen):
                app._cp_stories_loading = False
                # Enrichment (incl. the AI complexity call) is now truly done, so
                # the estimate is trustworthy — drop the "provisional" state. The
                # repaint below refreshes an on-screen plan to the real numbers AND
                # clears the badge / re-enables Export+Email in the same pass.
                app._cp_enriching = False
                # This is the ENRICHMENT-completion repaint (runs after the AI
                # complexity call). It's only needed to refresh a plan that is
                # ALREADY on screen (calculated) — e.g. the user generated while
                # enrichment was still in flight, so the hours want the real
                # work-units now. After a sprint change the plan is cleared
                # (_cp_calculated=False) and the story count already rendered when
                # the stories loaded, so this late full render just re-blanks the
                # same view seconds later — the visible "wipe once written" on
                # slower (network + AI) backends like Jira/Xray. On Azure
                # enrichment is instant so it landed behind the count render and
                # was never noticed. Gate it: no plan on screen → no redundant
                # repaint → no flash. (The enriched work-units are still stored on
                # _cp_rows for the next Generate regardless of this repaint.)
                if (getattr(app, "active", None) == "testplan"
                        and getattr(app, "_cp_calculated", False)):
                    # In-place refresh (badge off, real hours, AI banner) so the
                    # enrichment-completion update doesn't jump the scroll.
                    if not _cp_refresh_inplace(app):
                        try:
                            _repaint_unless_open(app, "_cp_sprint_open")
                        except Exception:
                            pass
    threading.Thread(target=_work, daemon=True).start()


def _cp_ai_scores(app, texts):
    """Get AI complexity scores without a Sprint Plan-specific time limit.

    This runs in the existing background enrichment thread, so a slow provider
    does not block the UI. Provider errors still fall back to the heuristic.
    """
    if not texts:
        return {}

    def _progress(done, total):
        # Live count + bar in the provisional banner (in place, no render).
        app._cp_ai_progress = (done, total)     # survives a re-render
        parts = getattr(app, "_cp_prov_parts", None)
        if not parts:
            return
        def _upd():
            try:
                cnt, bar = parts
                cnt.value = f"{done} / {total}"
                bar.value = (done / total) if total else None
                cnt.update()
                bar.update()
            except Exception:
                pass
        try:
            app.ui_safe(_upd)
        except Exception:
            pass
    try:
        return _fetch_cp_ai_complexity(app, texts, progress=_progress) or {}
    except Exception:
        return {}


def _cp_run_enrichment(app, gen):
    """Enrich the loaded stories (Azure priority/state/parent-feature + content
    heuristic + AI complexity) and (re)compute the estimate over the selected
    rows. Operates on app._cp_all_rows so a later selection change is already
    enriched; _cp_rows shares those dict objects, so the estimate sees the
    updated work-units. Shared by the initial load and the Regenerate path."""
    agg = app._cp_all_rows or []
    if not agg:
        return
    try:
        with _perf(f"cp.fetch_meta+features ({len(agg)} stories)"):
            # complexity+AI runs CONCURRENTLY with the meta->feature resolve
            # below (independent). The feature resolve alone has been seen
            # taking minutes on a slow Azure org; overlapping the AI call makes
            # enrichment wait max(meta+features, AI), not their sum.
            _cx = {}
            def _cx_chain():
                try:
                    _c, _t = _fetch_cp_complexity(app, [_sid(r["id"]) for r in agg])
                    _cx["comp"], _cx["texts"], _cx["ai"] = _c, _t, _cp_ai_scores(app, _t)
                except Exception:
                    _cx["comp"], _cx["texts"], _cx["ai"] = {}, {}, {}
            import threading as _th_cp
            _cx_t = _th_cp.Thread(target=_cx_chain, daemon=True)
            _cx_t.start()
            meta = _fetch_meta(app, [_sid(r["id"]) for r in agg])
            parent_ids = []
            for r in agg:
                m = meta.get(_sid(r["id"]), {})
                r["priority"] = m.get("priority", DEFAULT_PRIORITY)
                if m.get("state"):
                    r["state"] = m["state"]
                fid = _sid(m["parent_id"]) if m.get("parent_id") else None
                r["feature_id"] = fid
                if fid:
                    parent_ids.append(fid)
            fnames = _fetch_feature_names(app, list(set(parent_ids)))
            for r in agg:
                r["feature_name"] = (fnames.get(r.get("feature_id"), "")
                                     if r.get("feature_id") else "")
            # Content-complexity units per story → drives a non-random estimate.
            # The AI signal is best-effort: failure / no-credit just
            # leaves ai_scores empty and the blend falls back to the heuristic.
            _cx_t.join()
            comp, texts = (_cx.get("comp") or {}), (_cx.get("texts") or {})
            ai_scores = _cx.get("ai") or {}
            # Observability: how many stories got a USABLE AI score (survived the
            # parse/validation guards in _fetch_cp_ai_complexity) vs fell back to
            # the heuristic. Stored for the plan card + logged, so "did the AI
            # actually contribute?" is answerable without guessing.
            app._cp_ai_scored = len(ai_scores or {})
            app._cp_ai_total = len(texts or {})
            app._cp_ai_unscored = _cp_unscored_reasons(texts, ai_scores)
            try:
                import diag_log as _dl2
                _prov = getattr(E, "AI_PROVIDER", "") or "?"
                try:
                    _model = (E._ai_cfg() or {}).get("model", "?")
                except Exception:
                    _model = "?"
                _un = app._cp_ai_unscored or {}
                _dl2.log_warn("regression.cp_ai_enrichment",
                              f"AI scored {app._cp_ai_scored}/{app._cp_ai_total} "
                              f"stories (provider={_prov}, model={_model})"
                              + (f"; too little text: {_un.get('thin')}" if _un.get("thin") else "")
                              + (f"; no usable AI score: {_un.get('other')}" if _un.get("other") else ""))
            except Exception:
                pass
            comp = _cp_blend_complexity(comp, ai_scores)
            for r in agg:
                r["work_units"] = comp.get(_sid(r["id"]), 1.0)
    except Exception as _ex:
        try:
            import diag_log as _dl
            _dl.log("regression.cp_enrichment", _ex)
        except Exception:
            pass
    if gen != getattr(app, "_cp_stories_gen", gen):
        return                          # selection changed mid-enrich -> drop
    _cp_estimate_and_assign(app)


def _cp_refresh_inplace(app):
    """Prefer an in-place plan refresh (app._cp_apply_state, set while a plan is
    rendered) over a full render, so provisional/Generate/Regenerate transitions
    don't jump the scroll. Returns True if it dispatched an in-place update; the
    caller full-renders only when this returns False."""
    fn = getattr(app, "_cp_apply_state", None)
    if (callable(fn) and getattr(app, "active", None) == "testplan"
            and getattr(app, "_cp_calculated", False)):
        try:
            app.ui_safe(fn)
            return True
        except Exception:
            pass
    return False


def _cp_replan(app):
    """Regenerate: re-run enrichment over the already-loaded stories (fresh AI —
    the AI call isn't cached, so new scores → new hours) and re-estimate, WITHOUT
    re-fetching the sprint or resetting the story selection. This is what makes
    the Generate/Regenerate button actually produce a fresh plan instead of only
    refreshing when the sprint is deselected and reselected."""
    if not (app.connected and app.project):
        return
    if not app._cp_all_rows:
        return _cp_load_stories(app)    # nothing loaded yet -> full load
    app._cp_stories_gen = getattr(app, "_cp_stories_gen", 0) + 1
    _gen = app._cp_stories_gen
    app._cp_enriching = True
    app._cp_ai_progress = None      # fresh count in the banner
    # Keep the current plan on screen; badge it provisional while re-enriching.
    # Prefer an in-place refresh so re-clicking Regenerate doesn't jump the scroll.
    if not _cp_refresh_inplace(app):
        _repaint_unless_open(app, "_cp_sprint_open")

    def _work():
        try:
            _cp_run_enrichment(app, _gen)
        except Exception as ex:
            try:
                import diag_log
                diag_log.log("regression.cp_replan", ex)
            except Exception:
                pass
        finally:
            if _gen == getattr(app, "_cp_stories_gen", _gen):
                app._cp_enriching = False
                if (getattr(app, "active", None) == "testplan"
                        and getattr(app, "_cp_calculated", False)):
                    if not _cp_refresh_inplace(app):
                        try:
                            _repaint_unless_open(app, "_cp_sprint_open")
                        except Exception:
                            pass
    threading.Thread(target=_work, daemon=True).start()


def _cp_estimate_and_assign(app):
    """Estimate each story's hours from its CONTENT COMPLEXITY (acceptance-criteria
    /description size × priority weight), mapped into the user's [min, max] range —
    so bigger / higher-priority stories get more hours instead of a random number —
    then balance the resulting HOURS across resources. Both stay editable."""
    names = list(app._cp_res_names or [])
    lo, hi = float(app._cp_est_min or 1.0), float(app._cp_est_max or 8.0)
    if hi < lo:
        lo, hi = hi, lo
    rows = app._cp_rows or []

    # complexity score = content work-units × priority weight
    def _score(r):
        # A story's work_units is a NORMALIZED [0,1] complexity (see
        # _cp_blend_complexity) — the least-complex story is legitimately 0.0.
        # `... or 1.0` treated that 0.0 as "missing" and bumped it to 1.0, which
        # (since every other story is ≤1.0) shoved the LEAST-complex story to the
        # TOP of the estimate — the live "empty Test Story → 8 h, rich story → 1 h"
        # inversion. Distinguish None/missing from a real 0.0.
        _u = r.get("work_units")
        units = float(_u) if _u is not None else 1.0
        boost = PRIORITY_BOOST.get(r.get("priority", DEFAULT_PRIORITY), 1.0)
        return units * boost
    scores = [_score(r) for r in rows]
    smin = min(scores) if scores else 0.0
    smax = max(scores) if scores else 0.0
    span = (smax - smin) or 1.0
    # Map each score linearly into [lo, hi] (equal scores → midpoint), 0.5 h steps.
    for r, sc in zip(rows, scores):
        h = (lo + hi) / 2.0 if smax == smin else lo + (hi - lo) * (sc - smin) / span
        r["hours"] = round(h * 2) / 2.0

    # assignment: balance by HOURS, not story count. Greedy longest-processing-time
    # — assign each story (largest estimate first) to the least-loaded resource —
    # which is the same algorithm the Regression plan uses, so total hours per
    # person stay as even as possible. Deterministic (tie-break by id / name).
    if names:
        load = {n: 0.0 for n in names}
        for r in sorted(rows, key=lambda x: (-float(x.get("hours", 0) or 0), x["id"])):
            n = min(names, key=lambda nm: (load[nm], nm))
            r["assignee"] = n
            load[n] = round(load[n] + float(r.get("hours", 0) or 0), 2)
    else:
        for r in rows:
            r["assignee"] = ""


def _cp_payload(app):
    """Build the same payload shape plan_payload() returns, from the sprint rows —
    so every exporter and the email path work unchanged."""
    names = list(app._cp_res_names or [])
    rows = [{"id": r["id"], "title": r.get("title", ""), "state": r.get("state", ""),
             "priority": r.get("priority", DEFAULT_PRIORITY), "cases": 0, "boost": 1.0,
             "hours": round(float(r.get("hours", 0) or 0), 2),
             "assignee": r.get("assignee", "")} for r in (app._cp_rows or [])]
    total_hours = round(sum(r["hours"] for r in rows), 2)
    count = len(names) or 1
    per_person = round(total_hours / count, 2)
    # Sprint Plan always estimates effort (no Section 3-style toggle here —
    # that's Regression Plan only) so this is always "on"; added purely for
    # parity with plan_payload()'s shape, since _plan_html() and the
    # exporters now read total_days/hours_per_person_days/per-resource days.
    total_days = round(total_hours / WORK_DAY_HOURS, 2)
    per_person_days = round(per_person / WORK_DAY_HOURS, 2)
    workload = []
    if names:
        st = {n: 0 for n in names}
        hr = {n: 0.0 for n in names}
        for r in rows:
            a = r.get("assignee")
            if a in st:
                st[a] += 1
                hr[a] += r["hours"]
        workload = [{"name": n, "stories": st[n], "cases": 0,
                     "hours": round(hr[n], 2),
                     "days": round(hr[n] / WORK_DAY_HOURS, 2)} for n in names]
    return {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "project": app.project, "plan_id": "",
            "plan_name": (app._cp_sprint_name
                         or _sprint_range_label(app._cp_sprint_paths or [])),
            "report_title": "Sprint Plan", "mode": "create",
            "plans": [], "avg_minutes_per_case": 0,
            "priority_boost": {}, "resources_count": len(names),
            "resource_names": names, "stories": rows, "workload": workload,
            "total_stories": len(rows), "total_cases": 0,
            "total_hours": total_hours, "hours_per_person": per_person,
            "effort_mode": True,
            "total_days": total_days, "hours_per_person_days": per_person_days,
            # Same backend labels/links plan_payload() carries — this payload
            # feeds the SAME _plan_html() and exporters (see the parity comment
            # above), so without them the Sprint Plan email/export footer would
            # hardcode "Azure DevOps" and its story links would bypass the
            # backend seam. `_plan_html` and `_wi_url` both fall back safely if
            # these are absent, so this is consistency rather than a crash fix.
            "case_store": backend_setup.case_store_label(app),
            "story_store": backend_setup.story_store_label(app),
            "story_urls": {str(r["id"]): (backend_setup.item_url(app, r["id"]) or "")
                           for r in rows if r.get("id") is not None}}


def _mode_toggle(app):
    """Segmented switch between the existing 'from test plans' report and the new
    'from a sprint' report."""
    def _seg(label, mode_id):
        on = (getattr(app, "_reg_mode", "existing") == mode_id)
        def _go(e, m=mode_id):
            app._reg_mode = m
            app.ui_safe(app.render)
        return ft.Container(
            ft.Text(label, size=12.5, weight=ft.FontWeight.BOLD,
                    color=("#FFFFFF" if on else T.INK_3)),
            on_click=_go, padding=ft.Padding.symmetric(vertical=8, horizontal=16),
            bgcolor=(T.VIOLET if on else T.CARD), border_radius=T.R,
            border=ft.Border.all(1, T.VIOLET if on else T.BORDER_2))
    return ft.Row([_seg(strings.t("reg_from_test_plans"), "existing"),
                   _seg(strings.t("reg_from_a_sprint"), "create")], spacing=8)


def test_plan_screen(app):
    """Entry point for the 'Test Plan' nav tab — a sprint-based effort report."""
    _init(app)
    from main import card, sec_head, field_label, green_btn, ghost_btn  # noqa: F401
    if not app.readonly and not (app.connected and app.project):
        return locked_state(
            app, strings.t("nav_testplan"),
            strings.t("testplan_subtitle"),
            strings.t("reg_locked_sprint_msg", store=backend_setup.story_store_label(app)))
    app._reg_mode = "create"
    return _create_screen(app)


def _create_screen(app):
    from main import (card, sec_head, field_label, green_btn, ghost_btn,
                      primary_btn, searchable_dropdown)
    _cp_load_iterations(app)
    _flush_toasts(app)

    names = list(app._cp_res_names or [])
    count = app._cp_res_count
    mismatch = bool(count) and bool(names) and count != len(names)

    # ── Card 1: sprint(s) — checkbox multiselect with Select all ──
    def _sprint_names():
        names = []
        for p in app._cp_sprint_paths:
            it = next((x for x in app._cp_iterations if x["path"] == p), None)
            if it:
                names.append(it["name"] if it.get("label") else (_sprint_num(it["name"]) or it["name"]))
        return names

    def _after_sprint_change():
        # Compact range ("Sprint 1 to Sprint 4") instead of listing every
        # selected sprint — see _sprint_range_label(); this feeds the email
        # and every exporter via _cp_payload()'s plan_name field.
        app._cp_sprint_name = _sprint_range_label(_sprint_names())
        app._cp_calculated = False
        app._cp_calc_msg = None
        app._cp_sprint_invalid = False
        _cp_load_stories(app)

    def _toggle_sprint(key, checked):
        s = set(app._cp_sprint_paths)
        s.add(key) if checked else s.discard(key)
        app._cp_sprint_paths = [p for p in (x["path"] for x in app._cp_iterations) if p in s]
        _after_sprint_change()

    def _all_sprints(checked):
        app._cp_sprint_paths = [x["path"] for x in app._cp_iterations] if checked else []
        _after_sprint_change()

    def _open_sprints():
        was = app._cp_sprint_open
        app._cp_sprint_open = not was
        # On CLOSE, flush any repaint deferred while the panel was open (loaded
        # stories/count show now; the panel is closed, so nothing jumps).
        if was and not app._cp_sprint_open:
            app._flush_deferred_render()

    sprint_picker = (
        ft.Container(_txt(strings.t("reg_loading_sprints"), color=T.INK_3, size=12), padding=10)
        if app._cp_iter_loading else
        _checkbox_multiselect(
            [(it["path"], it.get("label") or
              ((_sprint_num(it["name"]) or it["name"]) + f"   ·   {it['path']}"))
             for it in app._cp_iterations],
            app._cp_sprint_paths, _toggle_sprint, _all_sprints,
            is_open=app._cp_sprint_open, on_open=_open_sprints,
            placeholder=strings.t("reg_select_sprints"),
            empty=strings.t("reg_no_sprints"),
            page=app.page, app=app, sync_key="cp_sprints",
            invalid=getattr(app, "_cp_sprint_invalid", False)))

    picked = ft.Container()
    if app._cp_sprint_paths:
        def _sprint_chip(path, name):
            return ft.Container(
                ft.Row([
                    ft.Text(name, size=12, weight=ft.FontWeight.BOLD, color=T.VIOLET_INK,
                            font_family=T.F_MONO),
                    ft.GestureDetector(
                        content=ft.Icon(ft.Icons.CLOSE, size=12, color=T.VIOLET_INK),
                        on_tap=(lambda e, pp=path: _toggle_sprint(pp, False)),
                        mouse_cursor=ft.MouseCursor.CLICK),
                ], spacing=5, tight=True),
                padding=ft.Padding.only(left=10, right=7, top=5, bottom=5),
                bgcolor=T.VIOLET_SOFT, border_radius=T.R_SM,
                border=ft.Border.all(1, "#D9D2FF"),
                on_hover=_chip_hover, animate_scale=120)
        _sp_chips = []
        for _p in app._cp_sprint_paths:
            _it = next((x for x in app._cp_iterations if x["path"] == _p), None)
            _nm = (_sprint_num(_it["name"]) or _it["name"]) if _it else _p
            _sp_chips.append(_sprint_chip(_p, _nm))
        if len(_sp_chips) > 1:
            _sp_chips.append(_clear_chip(lambda e: _all_sprints(False)))
        sprint_chips = ft.Row(_sp_chips, wrap=True, spacing=6, run_spacing=6)
        # While loading we show nothing here — the bottom "Loading sprint stories…"
        # spinner already indicates progress. Once loaded, show the story count.
        _stories_status = (ft.Container()
                           if app._cp_stories_loading
                           else _txt(f"· {len(app._cp_all_rows or [])} stories", color=T.INK_3))
        picked = ft.Container(
            ft.Column([
                ft.Row([ft.Icon(ft.Icons.CHECK_CIRCLE, size=15, color=T.GREEN),
                        ft.Column([sprint_chips], expand=True),
                        _stories_status],
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.START),
            ], spacing=0),
            padding=ft.Padding.only(top=10))

    # ── Stories multiselect — narrow the picked sprint(s) to a subset ──
    # Same pattern as the Regression screen's story picker (checkbox multiselect
    # + chips + live count). _cp_all_rows is every story in the sprint; _cp_rows
    # is the selected subset the plan actually estimates. Handlers close over
    # _cp_calc_btn_cell / _calculate, which are defined lower in this function but
    # exist by the time a user interaction fires these.
    def _cp_apply_story_selection():
        sel = {str(x) for x in (app._cp_story_ids or [])}
        app._cp_rows = [r for r in (app._cp_all_rows or []) if str(r["id"]) in sel]
        app._cp_calculated = False
        app._cp_calc_msg = None
        cb = _cp_calc_btn_cell[0]
        if cb is not None:
            should = bool(app._cp_rows and app._cp_res_names) \
                and not getattr(app, "readonly", False)
            try:
                cb.opacity = 1.0 if should else 0.45
                cb.on_click = _calculate if should else None
                cb.update()
            except Exception:
                pass
        # Defer the full repaint while the panel is open (a render would snap the
        # open list back to the top — same reason the sprint picker defers); the
        # picker's close flushes it.
        _repaint_unless_open(app, "_cp_story_open")

    def _toggle_cp_story(key, checked):
        # `key` is str(id); recover the real id so its type is preserved (int
        # work-item id on Azure, string issue KEY on Jira/Xray — ADR-001).
        src = next((r for r in (app._cp_all_rows or []) if str(r["id"]) == key), None)
        sid = src["id"] if src else key
        ids = list(app._cp_story_ids or [])
        if checked and sid not in ids:
            ids.append(sid)
        elif not checked:
            ids = [x for x in ids if str(x) != key]
        app._cp_story_ids = ids
        _cp_apply_story_selection()

    def _all_cp_stories(checked):
        app._cp_story_ids = [r["id"] for r in (app._cp_all_rows or [])] if checked else []
        _cp_apply_story_selection()

    def _open_cp_stories():
        was = app._cp_story_open
        app._cp_story_open = not was
        app._cp_sprint_open = False
        if was and not app._cp_story_open:
            app._flush_deferred_render()

    stories_block = ft.Container()
    if app._cp_sprint_paths:
        if app._cp_stories_loading:
            story_field = _loading_field(strings.t("reg_loading_stories"))
        else:
            story_field = _checkbox_multiselect(
                [(str(r["id"]), f"[{r['id']}] {(r.get('title') or '')[:60]}")
                 for r in (app._cp_all_rows or [])],
                [str(x) for x in (app._cp_story_ids or [])],
                _toggle_cp_story, _all_cp_stories,
                is_open=app._cp_story_open, on_open=_open_cp_stories,
                placeholder=strings.t("reg_select_stories"), height=260,
                empty=strings.t("reg_no_stories_sprints"),
                page=app.page, app=app, sync_key="cp_stories")

        _cp_sel = {str(x) for x in (app._cp_story_ids or [])}
        _cp_sel_rows = [r for r in (app._cp_all_rows or []) if str(r["id"]) in _cp_sel]

        def _cp_story_chip(r):
            return ft.Container(
                ft.Row([
                    ft.Text(str(r["id"]), size=12, weight=ft.FontWeight.BOLD,
                            color=T.VIOLET_INK, font_family=T.F_MONO),
                    ft.GestureDetector(
                        content=ft.Icon(ft.Icons.CLOSE, size=12, color=T.VIOLET_INK),
                        on_tap=(lambda e, x=r["id"]: _toggle_cp_story(str(x), False)),
                        mouse_cursor=ft.MouseCursor.CLICK),
                ], spacing=5, tight=True),
                padding=ft.Padding.only(left=10, right=7, top=5, bottom=5),
                bgcolor=T.VIOLET_SOFT, border_radius=T.R_SM,
                border=ft.Border.all(1, "#D9D2FF"),
                on_hover=_chip_hover, animate_scale=120)

        _CP_STORY_CHIP_CAP = 40
        _cp_story_chip_ctrls = [_cp_story_chip(r) for r in _cp_sel_rows[:_CP_STORY_CHIP_CAP]]
        if len(_cp_sel_rows) > _CP_STORY_CHIP_CAP:
            _cp_story_chip_ctrls.append(ft.Container(
                ft.Text(strings.t("reg_more_count", n=len(_cp_sel_rows) - _CP_STORY_CHIP_CAP), size=12,
                        weight=ft.FontWeight.BOLD, color=T.INK_3),
                padding=ft.Padding.only(left=10, right=10, top=5, bottom=5),
                bgcolor=T.CARD_2, border_radius=T.R_SM))
        if len(_cp_sel_rows) > 1:
            _cp_story_chip_ctrls.append(_clear_chip(lambda e: _all_cp_stories(False)))

        stories_block = ft.Column([
            ft.Container(height=14),
            ft.Column([field_label(strings.t("reg_stories"), req=True), story_field], spacing=6),
            ft.Container(ft.Row(_cp_story_chip_ctrls, wrap=True, spacing=6, run_spacing=6),
                         padding=ft.Padding.only(top=10), visible=bool(_cp_sel_rows)),
            ft.Text(strings.t("reg_stories_of_selected", n=len(_cp_sel_rows), total=len(app._cp_all_rows or [])),
                    size=11, color=T.INK_3, weight=ft.FontWeight.BOLD,
                    visible=bool(app._cp_all_rows)),
        ], spacing=0)

    card1 = card(ft.Column([
        sec_head("1", strings.t("reg_sprint_stories")),
        ft.Container(height=10),
        ft.Column([field_label(strings.t("reg_sprints"), req=True), sprint_picker], spacing=6),
        picked,
        stories_block,
    ], spacing=0))

    # ── Card 2: resources (count + tester picker) ──
    # mutable cell so _res_changed can enable calc_btn after it's built
    _cp_calc_btn_cell = [None]

    def _res_changed():
        # Called by resource_name_picker after every mutation: any resource
        # list change invalidates a prior calculation and re-enables/disables
        # the Calculate button in place.
        app._cp_calculated = False
        app._cp_msg = None
        if app._cp_res_names and getattr(app, "_cp_res_invalid", False):
            app._cp_res_invalid = False
        cb = _cp_calc_btn_cell[0]
        if cb is not None:
            should_enable = bool(app._cp_rows and app._cp_res_names) \
                and not getattr(app, "readonly", False)
            try:
                cb.opacity = 1.0 if should_enable else 0.45
                cb.on_click = _calculate if should_enable else None
                cb.update()
            except Exception:
                pass

    def _on_count(e):
        v = (count_field.value or "").strip()
        app._cp_res_count = int(v) if v.isdigit() and int(v) > 0 else None
        if app._cp_res_count:
            app._cp_count_invalid = False
        # in-place: just update the count field border color; no layout change needed
        new_mismatch = bool(app._cp_res_count is not None and app._cp_res_names
                            and app._cp_res_count != len(app._cp_res_names))
        count_field.border_color = T.RED if new_mismatch else T.BORDER
        try:
            count_field.update()
        except Exception:
            pass

    def _on_min(e):
        try:
            app._cp_est_min = float(e.control.value or 1)
        except Exception:
            pass

    def _on_max(e):
        try:
            app._cp_est_max = float(e.control.value or 8)
        except Exception:
            pass

    count_field = ft.TextField(
        value=("" if count is None else str(count)), hint_text=strings.t("reg_eg_3"),
        keyboard_type=ft.KeyboardType.NUMBER, on_blur=_on_count, on_submit=_on_count,
        input_filter=_digits_only(),
        width=92, text_size=13,
        border_color=(T.RED if (mismatch or getattr(app, "_cp_count_invalid", False))
                      else T.BORDER), focused_border_color=T.VIOLET,
        border_radius=T.R,
        content_padding=ft.Padding.symmetric(vertical=12, horizontal=10))
    resource_picker = resource_name_picker(
        app, "_cp_res_names", is_open_key="_cp_res_open", sync_key="cp_resources",
        invalid=getattr(app, "_cp_res_invalid", False), on_change=_res_changed)

    warn = ft.Container()
    if mismatch:
        more = strings.t("reg_more_names") if len(names) > count else \
               strings.t("reg_fewer_names")
        warn = ft.Container(
            ft.Row([ft.Icon(ft.Icons.WARNING_AMBER, size=15, color=T.AMBER),
                    ft.Text(strings.t("reg_mismatch", count=count, names=len(names), more=more), size=12, color=T.AMBER,
                            weight=ft.FontWeight.W_500, expand=True)], spacing=8),
            padding=10, bgcolor=T.AMBER_SOFT, border_radius=T.R,
            border=ft.Border.all(1, "#EAD9A8"), margin=ft.Margin.only(top=10))

    def _num(v, on_change):
        return hover_field(ft.TextField(value=str(v), on_change=on_change, width=92, text_size=13,
                            border_color=T.BORDER, focused_border_color=T.VIOLET,
                            border_radius=T.R, keyboard_type=ft.KeyboardType.NUMBER,
                            content_padding=ft.Padding.symmetric(vertical=12, horizontal=10)))

    _estimate_info_box = ft.Container(
        ft.Row([
            ft.Icon(ft.Icons.AUTO_GRAPH, size=16, color=T.VIOLET_INK),
            ft.Column([
                ft.Text(strings.t("reg_estimates_complexity"),
                        size=11.5, weight=ft.FontWeight.BOLD, color=T.VIOLET_INK),
                _txt(strings.t("reg_estimate_note"),
                     color=T.INK_2, size=11.5, no_wrap=False),
            ], spacing=2, tight=True, expand=True),
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.START),
        expand=True, padding=12,
        bgcolor=getattr(T, "VIOLET_SOFT", T.CARD_2), border_radius=T.R,
        border=ft.Border.all(1, "#D9D2FF"))
    _min_max_row = ft.Row([
        ft.Column([field_label(strings.t("reg_min_h")), _num(app._cp_est_min, _on_min)],
                  spacing=6),
        ft.Column([field_label(strings.t("reg_max_h")), _num(app._cp_est_max, _on_max)],
                  spacing=6),
    ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.START)
    import platform_caps as _pc_est
    if _pc_est.is_mobile():
        # Min h/story + Max h/story (two fixed-width=92 fields) + the
        # explanation box used to fight for space in a single 3-way Row —
        # on a ~390px phone that left the info box a barely-readable sliver
        # (the same squeeze pattern as card2/card3 above). Min/Max are narrow
        # enough to stay paired; the info box drops to its own full-width row.
        estimate_row = ft.Column([_min_max_row, ft.Container(height=10),
                                   _estimate_info_box], spacing=0)
    else:
        estimate_row = ft.Row([_min_max_row, _estimate_info_box], spacing=14,
                              vertical_alignment=ft.CrossAxisAlignment.START)

    card2 = card(ft.Column([
        sec_head("2", strings.t("reg_resources_estimate")),
        ft.Container(height=10),
        ft.Row([
            ft.Column([field_label(strings.t("reg_count"), req=True), hover_field(count_field)], spacing=6, tight=True),
            ft.Column([field_label(strings.t("reg_resources"), req=True), resource_picker], spacing=6, expand=True),
        ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.START),
        warn,
        ft.Container(height=14),
        estimate_row,
    ], spacing=0))

    # ── Assign & Estimate button ──
    # Mutable refs so _calculate can update these in-place.
    cp_calc_note_text = ft.Text("", size=12, color=T.AMBER, weight=ft.FontWeight.W_500,
                                expand=True)
    cp_calc_note_wrap = ft.Container(
        ft.Row([ft.Icon(ft.Icons.INFO_OUTLINE, size=15, color=T.AMBER), cp_calc_note_text],
               spacing=8),
        padding=10, bgcolor=T.AMBER_SOFT, border_radius=T.R,
        border=ft.Border.all(1, "#EAD9A8"), margin=ft.Margin.only(top=10),
        visible=bool(app._cp_calc_msg))
    if app._cp_calc_msg:
        cp_calc_note_text.value = app._cp_calc_msg

    def _calculate(e):
        if getattr(app, "readonly", False):
            return app._toast(strings.t("reg_ro_generate"))
        # Don't let two plans generate at once — running both starves Python's GIL
        # and makes every render freeze for tens of seconds (see qa_perf.log).
        if app._reg_busy:
            app._err(strings.t("reg_regression_generating"))
            return
        if getattr(app, "_auto_running", False):
            app._err(strings.t("reg_automation_running"))
            return
        # Commit the count field's CURRENT text before validating. On mobile a
        # button tap doesn't reliably blur the field first, so _on_count
        # (on_blur/on_submit) may not have fired and app._cp_res_count would be
        # stale/None — which wrongly failed the "Enter the resource count" check
        # below AND wiped the typed value on the re-render (count_field is
        # rebuilt from that None state). Read straight from the field instead.
        try:
            _cv = (count_field.value or "").strip()
            if _cv.isdigit() and int(_cv) > 0:
                app._cp_res_count = int(_cv)
                app._cp_count_invalid = False
        except Exception:
            pass
        if not app._cp_rows:
            if app._cp_all_rows:
                # stories loaded but the user deselected them all
                app._cp_calc_msg = "Select at least one story."
            else:
                app._cp_calc_msg = "Pick a sprint with stories first."
                app._cp_sprint_invalid = True
            app.render()   # repaint so the picker/message shows
            return
        if not app._cp_res_count:
            app._cp_calc_msg = "Enter the resource count."
            app._cp_count_invalid = True
            app.render()   # repaint so the count field turns red
            return
        if not app._cp_res_names:
            app._cp_calc_msg = "Add at least one resource name first."
            app._cp_res_invalid = True
            app.render()   # repaint so the resource field turns red
            return
        if app._cp_res_count != len(app._cp_res_names):
            app._cp_calc_msg = (f"Resource count ({app._cp_res_count}) must match the "
                                f"number of names added ({len(app._cp_res_names)}).")
            app._cp_count_invalid = True
            app._cp_res_invalid = True
            app.render()   # repaint so both fields turn red
            return
        app._cp_calc_msg = None
        app._cp_sprint_invalid = False
        app._cp_count_invalid = False
        app._cp_res_invalid = False
        cp_calc_note_wrap.visible = False
        try: cp_calc_note_wrap.update()
        except Exception: pass

        # In-place busy-flip — deliberately NOT a full app.render(). This used to
        # re-render immediately so the previous sprint table was replaced by the
        # spinner + skeleton, but that's the exact bug found and fixed on the
        # Regression Plan's Generate button (see DEV_ROADMAP cont'd #21): a full
        # render here briefly SHRINKS the page, which clamps the scroll position
        # and overwrites app._scroll_offset with the smaller clamped value — so
        # when the real table renders at completion, the restore lands in the
        # wrong place. Same button, same table-replaced-by-skeleton pattern, same
        # bug. Fix: never shrink the page on click — leave the previous table
        # exactly where it is, just flip the button + spinner in place.
        app._cp_busy = True
        try:
            calc_btn.opacity = 0.45
            calc_btn.shadow = None
            calc_btn.on_click = None
            calc_btn.content.controls[-1].value = strings.t("reg_generating")
            calc_btn.update()
        except Exception:
            pass
        try:
            cp_spinner.visible = True
            cp_spinner.content.controls[-1].value = strings.t("reg_generating_sprint")
            cp_spinner.update()
        except Exception:
            pass

        def _do():
            with _perf(f"cp.generate_render ({len(app._cp_rows)} stories)"):
                _cp_estimate_and_assign(app)
                app._cp_calculated = True
                app._cp_busy = False
                if getattr(app, "active", None) == "testplan":
                    # Still one full render to build the results table (unavoidable
                    # — it only exists in the tree once calculated). No corruption
                    # risk anymore: the busy-flip above never touched
                    # app._scroll_offset, so the automatic offset-based
                    # _restore_scroll() lands in the right place on its own.
                    app.render()
        app.ui_safe(_do)

    # Once a plan is already on screen, Regenerate re-runs the FULL pipeline
    # (fresh enrichment incl. a new AI call → new work-units → new hours) via
    # _cp_replan, not just _cp_estimate_and_assign — otherwise the estimate is
    # deterministic and re-clicking looked like a no-op, only changing when the
    # sprint was deselected/reselected. First-time Generate still uses _calculate.
    _cp_regen = bool(app._cp_calculated) and not app._cp_busy \
        and bool(app._cp_rows and app._cp_res_names)
    _cp_gen_click = (lambda e: _cp_replan(app)) if _cp_regen else _calculate
    calc_btn = primary_btn(strings.t("reg_generating") if app._cp_busy
                           else (strings.t("reg_regenerate_sprint") if _cp_regen else strings.t("reg_generate_sprint")),
                           icon=(ft.Icons.REFRESH if _cp_regen else ft.Icons.CALCULATE),
                           on_click=(None if app._cp_busy else _cp_gen_click),
                           disabled=app._cp_busy or not (app._cp_rows and app._cp_res_names))
    _cp_calc_btn_cell[0] = calc_btn   # wire so _res_changed can enable it in place

    # ── results / plan (after Assign & Estimate) ──
    results = None
    # While generating, don't build the old table — the body shows the spinner +
    # skeleton instead, then the fresh table replaces it on completion.
    if app._cp_calculated and app._cp_rows and app._cp_res_names and not app._cp_busy:

        # --- live, in-place builders (no full re-render → scroll is preserved) ---
        def _kpis():
            d2 = plan_payload(app)
            return kpi_tiles_mobile([
                _kpi_tile(strings.t("reg_kpi_stories"), str(d2["total_stories"])),
                _kpi_tile(strings.t("reg_kpi_total_effort"), f"{d2['total_hours']} h"),
                _kpi_tile(strings.t("reg_kpi_per_person"), f"{d2['hours_per_person']} h", T.GREEN),
            ])

        def _workload():
            d2 = plan_payload(app)
            if not d2["workload"]:
                return ft.Container()
            maxw = max((w["hours"] for w in d2["workload"]), default=0) or 1
            cards_wl = [ft.Container(ft.Column([
                ft.Row([_avatar(w["name"], 32),
                        ft.Column([_txt(w["name"], color=T.INK, weight=ft.FontWeight.BOLD, size=14),
                                   _txt(f"{w['stories']} stories", color=T.INK_3, size=11)],
                                  spacing=1, tight=True, expand=True),
                        _txt(f"{w['hours']} h", color=T.INK, weight=ft.FontWeight.BOLD,
                             size=16, no_wrap=True)],
                       spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Container(height=12), _bar(w["hours"] / maxw, T.VIOLET, 8),
            ], spacing=0), width=300, padding=14, bgcolor=T.CARD,
                border=ft.Border.all(1, T.BORDER_2), border_radius=T.R)
                for w in d2["workload"]]
            return ft.Column([
                ft.Container(height=16),
                ft.Text(strings.t("reg_resource_workload"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
                ft.Container(height=10),
                ft.Row(cards_wl, spacing=14, wrap=True, run_spacing=14,
                       vertical_alignment=ft.CrossAxisAlignment.START)], spacing=0)

        def _refresh_totals():
            kpi_strip.controls = kpi_pairs(_kpis())
            workload_holder.content = _workload()
            kpi_strip.update(); workload_holder.update()

        def _refresh_all():
            _cp_row_cache.clear()          # row set changed (delete) -> drop memo
            plan_col.controls = [hdr] + _trows()
            plan_col.update(); _refresh_totals()

        def _edit_hours(sid):
            def _h(e):
                try:
                    v = float(e.control.value or 0)
                except Exception:
                    return
                for r in app._cp_rows:
                    if r["id"] == sid:
                        r["hours"] = round(v, 2); break
                _refresh_totals()          # update KPIs + workload, keep field focused
            return _h

        def _edit_assignee(sid):
            def _a(e):
                for r in app._cp_rows:
                    if r["id"] == sid:
                        r["assignee"] = e.control.value or ""; break
                _refresh_totals()
            return _a

        def _delete_story(sid):
            def _do():
                app._cp_rows = [r for r in app._cp_rows if r["id"] != sid]
                # keep the Stories multiselect in sync with an inline delete
                app._cp_story_ids = [x for x in (app._cp_story_ids or [])
                                     if str(x) != str(sid)]
                _refresh_all()             # rebuild table + recalc, no scroll jump
                try:
                    app._toast(strings.t("reg_removed_sprint", sid=sid))
                except Exception:
                    pass
            def _d(e):
                if getattr(app, "readonly", False):
                    return app._toast(strings.t("reg_ro_modify"))
                app._confirm(
                    strings.t("au_remove_story_q"),
                    f"Remove story {sid} from the sprint plan and recalculate the "
                    f"workload? This doesn't change anything in {backend_setup.story_store_label(app)}.",
                    _do, yes_label="Remove")
            return _d

        import platform_caps as _pc_plan
        _m_plan = _pc_plan.is_mobile()
        # TITLE: fills the window on desktop; a fixed width on mobile so it
        # can't collapse to 0 inside the sideways-scrolling table.
        _title_w = 200 if _m_plan else None
        hdr = ft.Container(
            ft.Row([ft.Container(width=34),
                    _txt(strings.t("reg_col_story"), color=T.INK_2, size=10.5, weight=ft.FontWeight.BOLD, width=84),
                    _txt(strings.t("reg_col_title"), color=T.INK_2, size=10.5, weight=ft.FontWeight.BOLD,
                         expand=(None if _m_plan else True), width=_title_w),
                    _txt("P", color=T.INK_2, size=10.5, weight=ft.FontWeight.BOLD, width=44),
                    _txt(strings.t("reg_col_hours"), color=T.INK_2, size=10.5, weight=ft.FontWeight.BOLD, width=110),
                    _txt(strings.t("reg_col_assignee"), color=T.INK_2, size=10.5, weight=ft.FontWeight.BOLD, width=180)],
                   spacing=10),
            padding=ft.Padding.symmetric(vertical=11, horizontal=12),
            bgcolor=T.CARD_2,
            border=ft.Border.only(bottom=ft.BorderSide(1, T.BORDER)))

        # Memoize editable rows by story id so a collapse / page-flip REUSES the
        # already-built Dropdown+TextField controls instead of reconstructing them
        # (rebuilding ~25 dropdowns per interaction was the Sprint-table lag).
        _cp_row_cache = {}

        def _story_row(r, i):
            hours_f = ft.TextField(
                value=str(r["hours"]), on_change=_edit_hours(r["id"]),
                width=92, text_size=13, border_color=T.BORDER,
                focused_border_color=T.VIOLET, border_radius=T.R,
                keyboard_type=ft.KeyboardType.NUMBER,
                content_padding=ft.Padding.symmetric(vertical=8, horizontal=8))
            assignee_dd = ft.Dropdown(
                value=r["assignee"] or None, width=142, text_size=13,
                options=[ft.DropdownOption(key=n, text=n) for n in app._cp_res_names],
                on_select=_edit_assignee(r["id"]), border_color=T.BORDER,
                border_radius=T.R, content_padding=ft.Padding.symmetric(vertical=6, horizontal=8))
            assignee_cell = ft.Row(
                [_avatar(r.get("assignee", ""), 26), hover_field(assignee_dd)],
                spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
            del_btn = ft.IconButton(
                icon=ft.Icons.DELETE_OUTLINE, icon_size=18, icon_color=T.RED,
                tooltip=strings.t("reg_remove_recalc"),
                on_click=_delete_story(r["id"]),
                width=34, height=34,
                style=ft.ButtonStyle(padding=ft.Padding.all(0),
                                     shape=ft.RoundedRectangleBorder(radius=8)))
            return ft.Container(
                ft.Row([ft.Container(del_btn, width=34),
                        _id_link(app, r["id"], color=T.VIOLET_INK,
                                 weight=ft.FontWeight.BOLD, width=84,
                                 font_family=T.F_MONO),
                        _txt(r["title"] or "—", color=T.INK,
                             expand=(None if _m_plan else True), width=_title_w),
                        ft.Container(_pri_pill(r.get("priority", DEFAULT_PRIORITY)), width=44),
                        ft.Container(hover_field(hours_f), width=110),
                        ft.Container(assignee_cell, width=180)],
                       spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(vertical=6, horizontal=12),
                bgcolor=(T.CARD if i % 2 == 0 else T.CARD_2),
                border=ft.Border.only(bottom=ft.BorderSide(1, T.BORDER_2)))

        def _row_for(r, i):
            c = _cp_row_cache.get(r["id"])
            if c is None:
                c = _story_row(r, i)
                _cp_row_cache[r["id"]] = c
            else:
                c.bgcolor = (T.CARD if i % 2 == 0 else T.CARD_2)   # keep zebra correct
            return c

        def _toggle_cp_feature(fname):
            def _h(e):
                _off = getattr(app, "_scroll_offset", 0) or 0
                cf = set(getattr(app, "_cp_collapsed_features", set()))
                opening = fname in cf
                leaving = [] if opening else _cp_group_rows.get(fname, [])
                motion.fade_out(app, plan_col, leaving)
                cf.discard(fname) if opening else cf.add(fname)
                app._cp_collapsed_features = cf
                try:
                    rows = [hdr] + _trows()
                    motion.restore(leaving)          # these rows are cached
                    entering = _cp_group_rows.get(fname, []) if opening else []
                    motion.prepare(entering, dy=0.2)
                    plan_col.controls = rows
                    plan_col.update()
                    motion.reveal(app, plan_col, entering)
                    _keep_scroll(app, _off)
                except Exception:
                    app.render()
            return _h

        _cp_group_rows = {}      # feature name -> its rows on the current page

        _CP_PAGE = 25  # paginate so a 500-story sprint doesn't build 4000+ controls

        def _trows():
            # Paginate FIRST (one small page of stories at a time), then group that
            # page by feature with collapsible headers — same pattern as the
            # Regression Plan table. Building every story's editable row at once was
            # the cause of the multi-second / multi-minute Sprint Plan renders.
            from collections import OrderedDict as _OD
            allrows = app._cp_rows or []
            # If the resource roster changed, cached dropdown options are stale —
            # drop the cache so rows rebuild with the new assignee list.
            _sig = tuple(app._cp_res_names or [])
            if _cp_row_cache.get("__sig") != _sig:
                _cp_row_cache.clear()
                _cp_row_cache["__sig"] = _sig
            total = max(1, -(-len(allrows) // _CP_PAGE))
            pg = max(0, min(getattr(app, "_cp_table_page", 0), total - 1))
            page_rows = allrows[pg * _CP_PAGE:(pg + 1) * _CP_PAGE]

            groups = _OD()
            for r in page_rows:
                groups.setdefault(r.get("feature_name") or "No Feature", []).append(r)
            has_features = any(g != "No Feature" for g in groups)

            out, i = [], 0
            _cp_group_rows.clear()
            if not has_features:
                out = [_row_for(r, k) for k, r in enumerate(page_rows)]
            else:
                coll = getattr(app, "_cp_collapsed_features", set())
                for fname, frows in groups.items():
                    is_c = fname in coll
                    fid = frows[0].get("feature_id") if frows else None
                    fl = f"[{fid}]  " if fid else ""
                    out.append(_feature_header(app, f"{fl}{fname}", len(frows),
                                               is_c, _toggle_cp_feature(fname)))
                    if not is_c:
                        group = _cp_group_rows[fname] = []
                        for r in frows:
                            group.append(_row_for(r, i))
                            i += 1
                        out.extend(group)

            if total > 1:
                def _cp_go(delta, p=pg, t=total):
                    def _h(e):
                        _off = getattr(app, "_scroll_offset", 0) or 0
                        app._cp_table_page = max(0, min(p + delta, t - 1))
                        try:
                            plan_col.controls = [hdr] + _trows()
                            plan_col.update()
                            _keep_scroll(app, _off)
                        except Exception:
                            app.render()
                    return _h
                def _pager():
                    # Built twice — above AND below the rows — so the next page
                    # is reachable from either end: a page flip keeps the
                    # scroll position (see _keep_scroll), and this Flet build
                    # can't reliably scroll to the table's top.
                    return ft.Container(ft.Row([
                        ghost_btn(strings.t("reg_prev"), on_click=(None if pg == 0 else _cp_go(-1))),
                        _txt(f"Page {pg + 1} of {total}  ·  "
                             f"rows {pg * _CP_PAGE + 1}–{min((pg + 1) * _CP_PAGE, len(allrows))} "
                             f"of {len(allrows)}", size=12, color=T.INK_3),
                        ghost_btn(strings.t("reg_next"), on_click=(None if pg >= total - 1 else _cp_go(1))),
                    ], alignment=ft.MainAxisAlignment.CENTER, spacing=16),
                        padding=ft.Padding.symmetric(vertical=10))
                out = [_pager()] + out + [_pager()]
            return out

        # Column of paired Rows → exactly 2 tiles per line on mobile (see
        # kpi_pairs); a single equal-share Row on desktop.
        kpi_strip = ft.Column(kpi_pairs(_kpis()), spacing=10)
        # Keep plan_col a Column (its identity + .controls refresh is reused by
        # _toggle_cp_feature's collapse). On mobile give it a fixed min-width
        # (so TITLE, a fixed width there too, doesn't collapse) and scroll the
        # whole table sideways at the CONTAINER level — 34+84+200+44+110+180 +
        # 5×10 spacing + 24 padding ≈ 726.
        plan_col = ft.Column([hdr] + _trows(), spacing=0,
                             width=(726 if _m_plan else None))
        _plan_inner = (ft.Row([plan_col], scroll=ft.ScrollMode.AUTO, spacing=0)
                       if _m_plan else plan_col)
        table = ft.Container(_plan_inner, border=ft.Border.all(1, T.BORDER),
                             border_radius=T.R, clip_behavior=ft.ClipBehavior.HARD_EDGE)
        workload_holder = ft.Container(content=_workload())
        workload_ui = workload_holder

        _cp_status_cell = [None]

        def _set_cp_status(kind, text):
            app._cp_msg = (kind, text)
            sc = _cp_status_cell[0]
            if sc is None:
                app.ui_safe(app.render); return
            ok = (kind == "ok")
            sc.bgcolor = T.CARD
            sc.visible = True
            try:
                row = sc.content
                row.controls[0].name = (ft.Icons.CHECK_CIRCLE if ok
                                        else ft.Icons.ERROR_OUTLINE)
                row.controls[0].color = T.GREEN if ok else T.RED
                row.controls[1].value = text
                row.controls[1].color = T.GREEN if ok else T.RED
                sc.update()
            except Exception:
                app.ui_safe(app.render)

        exports_col, _cp_export_status = _export_row(app, _set_cp_status)
        _cp_status_cell[0] = _cp_export_status

        def _email(e):
            if getattr(app, "_cp_emailing", False):
                app._toast(strings.t("reg_already_sending"))
                return
            to = [a.strip() for a in re.split(r"[,\s;]+", (app._cp_email_to or ""))
                  if a.strip()]
            if not to:
                app._err(strings.t("reg_enter_recipient"))
                return
            if not (E.ensure_sender_creds() if hasattr(E, "ensure_sender_creds")
                    else getattr(E, "GMAIL_APP_PASS", "")):
                app._err(strings.t("reg_no_gmail_pw"))
                return
            app._cp_email_to = ", ".join(to)
            app._cp_emailing = True
            app._cp_msg = None
            app._toast(strings.t("reg_sending_sprint"))
            _b = getattr(app, "_cp_send_btn", None)   # grey the button IN PLACE (no full render)
            if _b is not None:
                try: _b.disabled = True; _b.opacity = 0.55; _b.update()
                except Exception: pass

            def work():
                try:
                    d = plan_payload(app)
                    # Auto-attach the Excel plan (primary) alongside the Word doc.
                    attach = []
                    for _exp in (export_xlsx, export_docx):
                        try:
                            attach.append(_exp(app))
                        except Exception:
                            pass
                    subj = f"Sprint Plan — {d['plan_name'] or d['project']}"
                    ok, err = E.send_report(to, subj, _plan_html(d), attachments=attach)
                    kind = "ok" if ok else "err"
                    text = strings.t("reg_emailed_to", to=', '.join(to)) if ok else (err or strings.t("reg_email_failed"))
                except Exception as ex:
                    kind, text = "err", strings.t("reg_email_failed_ex", err=str(ex)[:160])
                app._cp_emailing = False
                def _fin(k=kind, t=text):
                    _b2 = getattr(app, "_cp_send_btn", None)   # re-enable IN PLACE
                    if _b2 is not None:
                        try: _b2.disabled = False; _b2.opacity = 1.0; _b2.update()
                        except Exception: pass
                    app._toast(t) if k == "ok" else app._err(t)
                app.ui_safe(_fin)
            threading.Thread(target=work, daemon=True).start()

        app._cp_send_btn = green_btn(strings.t("reg_email_plan"), icon=ft.Icons.SEND, on_click=_email)
        email_picker = email_recipient_picker(
            app, "_cp_email_to", is_open_key="_cp_email_open", sync_key="cp_emails",
            trailing=app._cp_send_btn)
        email_row = ft.Column([
            ft.Text(strings.t("reg_email_hdr"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
            ft.Container(height=8),
            email_picker,
        ], spacing=0)

        def _assign_testers(e):
            rows = [{"id": r["id"], "name": r.get("assignee", "")}
                    for r in app._cp_rows if r.get("assignee")]
            if not rows:
                _set_cp_status("err", "Assign resources to stories first.")
                return
            app._cp_assigning = True
            app._cp_msg = None

            def work():
                try:
                    res = E.assign_testers(app.project, rows)
                except Exception as ex:
                    res = {"ok": 0, "errors": [str(ex)[:160]]}
                errs = res.get("errors", [])
                n = res.get("ok", 0)
                if n and not errs:
                    kind, text = "ok", (f"Assigned {n} stories to the "
                                        f"Assigned To Tester field in Azure.")
                elif n:
                    kind, text = "err", (f"Assigned {n}; {len(errs)} failed — "
                                         + "  ·  ".join(errs[:4])
                                         + ("  …" if len(errs) > 4 else ""))
                else:
                    kind, text = "err", ("  ·  ".join(errs[:5]) or "Nothing assigned.")
                app._cp_assigning = False
                app.ui_safe(lambda k=kind, t=text: _set_cp_status(k, t))
            threading.Thread(target=work, daemon=True).start()

        assign_note = ft.Container(
            ft.Row([ft.Icon(ft.Icons.INFO_OUTLINE, size=15, color=T.INK_3),
                    _txt(strings.t("reg_assign_note"),
                         color=T.INK_3, size=11.5, expand=True)], spacing=8),
            padding=10, bgcolor=T.CARD, border_radius=T.R,
            border=ft.Border.all(1, T.BORDER_2), margin=ft.Margin.only(top=12))

        # PROVISIONAL GATE — the plan can be generated the moment the story list
        # loads, but the estimate isn't trustworthy until enrichment (Azure
        # priority + content heuristic + the AI complexity call) finishes. While
        # that's in flight, badge the plan and lock the actions that would emit
        # the provisional numbers (Export / Email / Azure assign). The enrichment
        # completion repaint (see _cp_load_stories._work finally) rebuilds this
        # card with _cp_enriching False, which clears the badge + unlocks.
        _cp_prov = bool(getattr(app, "_cp_enriching", False))
        # Brand-cyan banner: title + unlock note on the left, a bold
        # "done / total" count badge on the right, and a progress bar under
        # them — the AI step updates the badge and bar in place.
        _prog = getattr(app, "_cp_ai_progress", None) or (0, 0)
        _cnt_txt = ft.Text((f"{_prog[0]} / {_prog[1]}" if _prog[1] else "…"),
                           size=15, weight=ft.FontWeight.W_900, color=T.VIOLET_INK,
                           font_family=T.F_MONO, no_wrap=True)
        _cnt_badge = ft.Container(
            ft.Row([ft.Icon(ft.Icons.AUTO_AWESOME, size=15, color=T.VIOLET_INK), _cnt_txt],
                   spacing=6, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.symmetric(vertical=6, horizontal=12), border_radius=999,
            bgcolor=ft.Colors.with_opacity(0.16, T.VIOLET),
            border=ft.Border.all(1, ft.Colors.with_opacity(0.45, T.VIOLET)),
            tooltip=strings.t("reg_prov_count_tip"))
        _prov_bar = ft.ProgressBar(value=((_prog[0] / _prog[1]) if _prog[1] else None),
                                   color=T.VIOLET, bgcolor=ft.Colors.with_opacity(0.15, T.VIOLET),
                                   bar_height=6, border_radius=99)
        app._cp_prov_parts = (_cnt_txt, _prov_bar)   # updated in place by the AI step
        prov_badge = ft.Container(
            ft.Column([
                ft.Row([
                    ft.ProgressRing(width=16, height=16, stroke_width=2.5, color=T.VIOLET),
                    ft.Column([
                        _txt(strings.t("reg_prov_scoring"), color=T.INK, size=13,
                             weight=ft.FontWeight.BOLD, no_wrap=False),
                        _txt(strings.t("reg_prov_unlock"), color=T.INK_2, size=11.5,
                             weight=ft.FontWeight.W_500, no_wrap=False),
                    ], spacing=2, expand=True, tight=True),
                    _cnt_badge,
                ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Container(height=10),
                _prov_bar,
            ], spacing=0, tight=True),
            padding=ft.Padding.symmetric(vertical=12, horizontal=14),
            bgcolor=getattr(T, "VIOLET_SOFT", T.CARD_2), border_radius=T.R,
            border=ft.Border.all(1, ft.Colors.with_opacity(0.40, T.VIOLET)),
            margin=ft.Margin.only(top=12), visible=_cp_prov)

        # Did the AI actually contribute? A prominent banner — icon chip + bold
        # title + detail — answering "is the AI enrichment really working?".
        # Hidden while refining, when the provisional badge covers it.
        def _ai_style():
            n = getattr(app, "_cp_ai_scored", None)
            m = getattr(app, "_cp_ai_total", 0) or 0
            if n and n > 0:
                return (strings.t("reg_ai_applied"),
                        strings.t("reg_ai_scored", n=n, total=m),
                        T.GREEN, ft.Icons.AUTO_AWESOME, T.GREEN_SOFT,
                        ft.Colors.with_opacity(0.35, T.GREEN))
            return (strings.t("reg_ai_unavailable"),
                    strings.t("reg_ai_size_only"),
                    T.INK_2, ft.Icons.INFO_OUTLINE, T.CARD_2, T.BORDER_2)

        def _unscored_lines():
            """Why some stories weren't AI-scored (only when the AI did run)."""
            if not getattr(app, "_cp_ai_scored", None):
                return []
            un = getattr(app, "_cp_ai_unscored", None) or {}
            out = []
            if un.get("thin"):
                out.append(_txt(strings.t("reg_ai_unscored_thin", n=len(un["thin"]),
                                          keys=_cp_keys_txt(un["thin"])),
                                color=T.AMBER, size=11.5, weight=ft.FontWeight.W_500,
                                no_wrap=False))
            if un.get("other"):
                out.append(_txt(strings.t("reg_ai_unscored_other", n=len(un["other"]),
                                          keys=_cp_keys_txt(un["other"])),
                                color=T.AMBER, size=11.5, weight=ft.FontWeight.W_500,
                                no_wrap=False))
            return ([ft.Container(height=4)] + out) if out else []

        def _ai_banner_row():
            title, sub, col, icon, _bg, _bd = _ai_style()
            return ft.Row([
                ft.Container(ft.Icon(icon, size=19, color=col),
                             width=36, height=36, alignment=ft.Alignment.CENTER,
                             bgcolor=ft.Colors.with_opacity(0.14, col), border_radius=10),
                ft.Column([
                    _txt(title, color=col, size=13.5, weight=ft.FontWeight.BOLD),
                    _txt(sub, color=T.INK_2, size=11.5, weight=ft.FontWeight.W_500,
                         no_wrap=False),
                    *_unscored_lines(),
                ], spacing=1, tight=True, expand=True),
            ], spacing=11, vertical_alignment=ft.CrossAxisAlignment.CENTER)

        _cp_ai_n = getattr(app, "_cp_ai_scored", None)
        _show_ai_line = (_cp_ai_n is not None) and (not _cp_prov)
        _ai0 = _ai_style()
        ai_line = ft.Container(
            _ai_banner_row(),
            padding=ft.Padding.symmetric(vertical=11, horizontal=13),
            bgcolor=_ai0[4], border_radius=T.R, border=ft.Border.all(1, _ai0[5]),
            margin=ft.Margin.only(top=12), visible=_show_ai_line)

        _exports_ui = ft.Container(exports_col, disabled=_cp_prov,
                                   opacity=0.5 if _cp_prov else 1.0)
        _email_ui = ft.Container(email_row, disabled=_cp_prov,
                                 opacity=0.5 if _cp_prov else 1.0)
        _assign_btn = green_btn(strings.t("reg_assigning") if app._cp_assigning
                                else strings.t("reg_assign_azure"),
                                icon=ft.Icons.PERSON_ADD,
                                on_click=(None if (app._cp_assigning or _cp_prov)
                                          else _assign_testers))
        try:
            if _cp_prov:
                _assign_btn.opacity = 0.5
        except Exception:
            pass

        def _apply_cp_state():
            """In-place refresh when the enrichment state flips (provisional →
            final): toggles the badge / AI banner +
            the Export/Email/Assign locks AND rebuilds the table + KPIs (hours
            change when enrichment lands) WITHOUT a full app.render(). The full
            render was what jumped the scroll on every Generate/Regenerate and
            provisional transition. Any stale-ref failure falls back to a render."""
            if getattr(app, "active", None) != "testplan":
                return
            prov = bool(getattr(app, "_cp_enriching", False))
            n = getattr(app, "_cp_ai_scored", None)
            show_ai = (n is not None) and (not prov)
            try:
                prov_badge.visible = prov
                _bg, _bd = _ai_style()[4], _ai_style()[5]
                ai_line.content = _ai_banner_row()
                ai_line.bgcolor = _bg
                ai_line.border = ft.Border.all(1, _bd)
                ai_line.visible = show_ai
                _exports_ui.disabled = prov
                _exports_ui.opacity = 0.5 if prov else 1.0
                _email_ui.disabled = prov
                _email_ui.opacity = 0.5 if prov else 1.0
                _assign_btn.on_click = (None if (getattr(app, "_cp_assigning", False) or prov)
                                        else _assign_testers)
                _assign_btn.opacity = 0.5 if prov else 1.0
                _refresh_all()   # table + KPIs + workload with the (possibly new) hours
                for _c in (prov_badge, ai_line,
                           _exports_ui, _email_ui, _assign_btn):
                    try:
                        _c.update()
                    except Exception:
                        pass
            except Exception:
                try:
                    app.ui_safe(app.render)
                except Exception:
                    pass
        app._cp_apply_state = _apply_cp_state

        results = card(ft.Column([
            sec_head("3", strings.t("reg_plan")), prov_badge,
            ft.Container(height=12), kpi_strip, ai_line,
            ft.Container(height=14), table, workload_ui,
            ft.Divider(height=22, color=T.BORDER),
            ft.Text(strings.t("reg_export_hdr"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
            ft.Container(height=8), _exports_ui,
            ft.Divider(height=22, color=T.BORDER),
            _email_ui,
            ft.Container(height=14),
            ft.Row([_assign_btn]),
            assign_note,
        ], spacing=0))

    # Generating / loading indicator (same style as the Regression Plan spinner).
    _cp_spin_label = (strings.t("reg_generating_sprint") if app._cp_busy
                      else f"Loading sprint stories from {backend_setup.story_store_label(app)}…")
    cp_spinner = ft.Container(
        ft.Row([ft.ProgressRing(width=18, height=18, stroke_width=2.5, color=T.VIOLET),
                ft.Text(_cp_spin_label,
                        size=12.5, color=T.INK_3, weight=ft.FontWeight.W_500)],
               spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(vertical=10, horizontal=12),
        margin=ft.Margin.only(top=10),
        bgcolor=getattr(T, "VIOLET_SOFT", T.CARD_2), border_radius=T.R,
        visible=bool(app._cp_stories_loading or app._cp_busy))

    body_children = [card1, ft.Container(height=14), card2,
                     ft.Container(height=16), calc_btn, cp_spinner, cp_calc_note_wrap]
    if results is not None:
        body_children += [ft.Container(height=16), results]
    elif app._cp_busy:
        # Skeleton only while GENERATING (matches the Regression Plan). During the
        # pre-generation story fetch the small "Loading sprint stories…" spinner is
        # enough — the big skeleton there just made the screen jump/expand.
        from main import card as _card, skeleton_rows as _skel
        body_children += [ft.Container(height=16), _card(_skel(6))]
    body = ft.Column(body_children, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
    return app.shell(strings.t("nav_testplan"),
                     strings.t("testplan_subtitle"), body)


def _flush_toasts(app):
    """Surface any newly-set status message (export / email / assign / calc) as a
    floating toast, in addition to the inline banner. Guards by remembered text so
    it fires once per new message, not on every render."""
    seen = getattr(app, "_toast_seen", None)
    if seen is None:
        seen = app._toast_seen = {}
    for slot in ("_reg_export_msg", "_reg_calc_msg", "_cp_msg", "_cp_calc_msg"):
        val = getattr(app, slot, None)
        if isinstance(val, (tuple, list)) and len(val) == 2:
            kind, text = val[0], val[1]
        elif isinstance(val, str) and val:
            kind, text = "err", val
        else:
            seen[slot] = None
            continue
        if not text or seen.get(slot) == text:
            continue
        seen[slot] = text
        try:
            if kind == "ok":
                app.ui_safe(lambda t=text: app._toast(t))
            else:
                app.ui_safe(lambda t=text: app._err(t))
        except Exception:
            pass


def _reg_busy_overlay(app):
    """Fast-to-build placeholder shown by screen() while main.py's render()
    does its two-phase "spinner now, real rebuild in the background" dance
    (see App.render()'s docstring).

    MUST go through app.shell() with the same title/sub/badge as the real
    screen below — an earlier version returned a bare, unwrapped Container
    and skipped shell() entirely, which is what builds the left nav rail +
    header (see App.shell()). That stripped the whole chrome away, so instead
    of a loading state inside the normal page, it showed as a blank/dark
    full-window overlay with nothing but the spinner floating in it.

    Deliberately has no picker/table/buttons/right-action of its own, so
    there's nothing to click inside the body until the real content lands —
    that's the "disable actions until this completes" half of the fix (the
    nav rail itself intentionally stays usable, same as the real screen's
    read-only mode); the animated ProgressRing is the other half."""
    spinner_card = ft.Container(
        ft.Column([
            ft.ProgressRing(width=42, height=42, stroke_width=3.5, color=T.VIOLET),
            ft.Container(height=18),
            ft.Text(strings.t("reg_updating_plan"), size=14.5,
                    weight=ft.FontWeight.BOLD, color=T.INK),
            ft.Container(height=4),
            ft.Text(strings.t("reg_just_a_moment"),
                    size=12, color=T.INK_3),
        ], spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
           alignment=ft.MainAxisAlignment.CENTER, tight=True),
        alignment=ft.Alignment.CENTER, expand=True, padding=40)
    # Top-level body is an ft.Column (matching the real screen's own
    # `body = ft.Column(body_children, ..., expand=True)` below) rather than a
    # bare Container — shell()'s _install_top_gap()/_find_scroller() only
    # recognize an ft.Column at this position, so anything else silently
    # skips the header-gap spacer it inserts on every other screen.
    body = ft.Column([spinner_card], spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
    return app.shell(strings.t("nav_regression"),
                      strings.t("reg_subtitle"),
                      body, badge=strings.t("reg_step_badge"))


def _reg_render_with_overlay(app):
    """Two-phase render for the ONE spot on Regression Plan that's genuinely
    slow: the Generate button's completion callback, which builds a fresh
    results table + KPI strip + workload cards for a 400+-story plan
    (0.5–3s+ depending on machine/cache state — see
    qa_perf_installed.log's "render[regression]: build 1600 ms" lines).

    Deliberately NOT hooked into app.render() generically (an earlier
    version did that, gated on _reg_selected_rows being truthy) — that also
    caught fast, everyday actions that happen to call app.render() while a
    plan already exists (opening the email recipient dropdown, closing a
    picker, etc.), forcing them through this same overlay + background-
    thread round trip and making them feel delayed/broken instead of fixing
    anything. Call this explicitly only where the render is actually slow.

    Must run the FIRST (fast) render via ui_safe — this is invoked from the
    Generate background worker thread, not the page thread."""
    def _show_overlay_then_real():
        import time as _pt
        app._reg_screen_busy = True
        _t0 = _pt.perf_counter()
        app.render()
        _perf_log(f"overlay: busy render dispatched+returned in "
                  f"{(_pt.perf_counter() - _t0) * 1000:.0f} ms")

        def _work():
            # Sleep briefly so the overlay's own page.update() has a real
            # chance to reach the client and paint BEFORE the real render's
            # page.update() follows — without this, a fast real render
            # (cached row controls from an earlier Generate this session can
            # make the "slow" table build finish in well under 300 ms) can
            # follow so closely behind that the two updates land almost
            # back-to-back and the overlay frame never gets painted at all.
            _pt.sleep(0.5)
            app._reg_screen_busy = False
            _perf_log("overlay: switching to real render now")
            app.ui_safe(app.render)
        app._bg(_work)
    app.ui_safe(_show_overlay_then_real)


def screen(app):
    if getattr(app, "_reg_screen_busy", False):
        _perf_log("screen(): _reg_screen_busy=True -> returning busy overlay")
        return _reg_busy_overlay(app)
    _init(app)
    _flush_toasts(app)
    from main import (card, sec_head, field_label, green_btn, ghost_btn,
                      primary_btn, searchable_dropdown)

    # ── gate: only needs a connection + a project ──
    if not app.readonly and not (app.connected and app.project):
        return locked_state(
            app, strings.t("nav_regression"),
            strings.t("reg_subtitle"),
            strings.t("reg_locked_regression_msg", store=backend_setup.story_store_label(app)))

    app._reg_mode = "existing"

    # lazy-load test plans (only when connected — a read-only viewer never is, so
    # an empty fetch can't loop into perpetual "loading" + re-render flashing)
    # Key on project: an empty plan list must count as "loaded" (the old
    # `not app._plans` guard is falsy for [] → reload + full-render loop).
    if (app.connected and not app._reg_plans_loading
            and getattr(app, "_reg_plans_for", None) != app.project):
        app._reg_plans_loading = True
        app._reg_plans_for = app.project

        def _lp():
            try:
                app._load_plans()
            except Exception:
                pass
            app._reg_plans_loading = False
            app.ui_safe(app.render)
        threading.Thread(target=_lp, daemon=True).start()

    selected_ids = [s["id"] for s in app._reg_selected]
    selected_plan_ids = [p["id"] for p in app._reg_plans_selected]

    # ── handlers ──
    def _add_plan(e):
        v = plan_dd.value
        if not v or not str(v).strip().isdigit():
            return
        pid = int(v)
        if pid not in selected_plan_ids:
            name = next((p["name"] for p in (app._plans or []) if p["id"] == pid), str(pid))
            app._reg_plans_selected.append({"id": pid, "name": name})
            # keep app.plan_id pointing at the first selected plan (Setup/back-compat)
            if not app.plan_id:
                app.plan_id = pid
                app.plan_name = name
            app._reg_selected_rows = []
            app._reg_export_msg = app._reg_calc_msg = None
            _reload_plan_stories(app)
        app.render()

    def _remove_plan(pid):
        app._reg_plans_selected = [p for p in app._reg_plans_selected if p["id"] != pid]
        # drop any selected stories that belonged to the removed plan
        app._reg_selected = [s for s in app._reg_selected if s.get("plan_id") != pid]
        # invalidate cached suite map for this plan
        try:
            app._reg_suite_cache.pop(pid, None)
        except Exception:
            pass
        if app.plan_id == pid:
            app.plan_id = (app._reg_plans_selected[0]["id"] if app._reg_plans_selected else None)
            app.plan_name = (app._reg_plans_selected[0]["name"] if app._reg_plans_selected else "")
        app._reg_selected_rows = []
        app._reg_export_msg = app._reg_calc_msg = None
        _sync = (getattr(app, "_dd_syncers", {}) or {}).get("reg_plans")
        if _sync:                        # untick the plan in the open dropdown
            try:
                _sync([str(p["id"]) for p in app._reg_plans_selected])
            except Exception:
                pass
        _reload_plan_stories(app)
        app.render()

    def _add_story(e):
        v = story_dd.value
        if not v or not str(v).strip().isdigit():
            return
        sid = int(v)
        if sid not in selected_ids:
            src = next((s for s in app._reg_plan_stories if s["id"] == sid), None)
            if src:
                app._reg_selected.append({"id": sid, "title": src.get("title", ""),
                                          "plan_id": src.get("plan_id")})
                app._reg_selected_rows = []
                app._reg_export_msg = app._reg_calc_msg = None
        app.render()

    def _remove_story(sid):
        app._reg_selected = [s for s in app._reg_selected if s["id"] != sid]
        app._reg_export_msg = app._reg_calc_msg = None
        _had_results = bool(app._reg_selected_rows)
        app._reg_selected_rows = []
        _sync = (getattr(app, "_dd_syncers", {}) or {}).get("reg_stories")
        if _had_results or not _sync:
            app.render()                 # a generated table must clear -> full render
        else:
            try:
                _sync([str(s["id"]) for s in app._reg_selected])   # untick in dropdown
                _refresh_story_externals()                         # chips + button
            except Exception:
                app.render()

    def _delete_row(sid):
        # inline-delete from the calculated plan table + recalculate
        def _do():
            app._reg_selected_rows = [r for r in (app._reg_selected_rows or [])
                                      if r.get("id") != sid]
            app._reg_selected = [s for s in app._reg_selected if s["id"] != sid]
            app._reg_export_msg = app._reg_calc_msg = None
            _fn = getattr(app, "_reg_refresh_results", None)
            _ok = False
            if app._reg_selected_rows and callable(_fn):
                try:
                    _fn()          # in-place refresh (fast) instead of full render
                    _ok = True
                except Exception:
                    _ok = False
            if not _ok:
                app.render()        # last row removed, or in-place refresh failed
            try:
                app._toast(strings.t("reg_removed_regression", sid=sid))
            except Exception:
                pass
        def _d(e):
            if getattr(app, "readonly", False):
                return app._toast(strings.t("reg_ro_modify"))
            app._confirm(
                strings.t("au_remove_story_q"),
                f"Remove story {sid} from the regression plan and recalculate the "
                f"effort? This doesn't change anything in {backend_setup.story_store_label(app)}.",
                _do, yes_label="Remove")
        return _d

    def _use_setup_selection(e):
        # ensure the Setup plan is among the selected plans so its cases count
        if app.plan_id and app.plan_id not in selected_plan_ids:
            app._reg_plans_selected.append(
                {"id": app.plan_id, "name": getattr(app, "plan_name", "") or str(app.plan_id)})
            _reload_plan_stories(app)
        # Carry Setup's selected story ids over in their NATIVE form (int on
        # Azure, issue KEY on Jira) — the picker stores them the same way and the
        # calc layer canonicalises via _sid. int(sid) crashed on a Jira key.
        _have = {_sid(s["id"]) for s in app._reg_selected}
        for sid in (app.story_ids or []):
            if _sid(sid) not in _have:
                app._reg_selected.append({"id": sid, "title": "", "plan_id": app.plan_id})
                _have.add(_sid(sid))
        app._reg_selected_rows = []
        app._reg_export_msg = app._reg_calc_msg = None
        app.render()

    def _add_name(e):
        raw = (name_field.value or "")
        # accept several names at once, separated by commas (or newlines)
        for piece in re.split(r"[,\n]+", raw):
            nm = piece.strip()
            if nm and nm not in app._reg_res_names:
                app._reg_res_names.append(nm)
        name_field.value = ""
        app._reg_export_msg = None
        if app._reg_res_names and getattr(app, "_reg_res_invalid", False):
            app._reg_res_invalid = False
            name_field.border_color = T.BORDER
        try:   # in-place update keeps the scroll position (full render snaps to top)
            name_chips.controls = [_res_chip(n, (lambda e, x=n: _remove_name(x)))
                                   for n in app._reg_res_names]
            name_chips_wrap.visible = bool(app._reg_res_names)
            name_chips_wrap.update(); name_field.update()
        except Exception:
            app.render()

    def _remove_name(nm):
        app._reg_res_names = [n for n in app._reg_res_names if n != nm]
        app._reg_export_msg = None
        try:
            name_chips.controls = [_res_chip(n, (lambda e, x=n: _remove_name(x)))
                                   for n in app._reg_res_names]
            name_chips_wrap.visible = bool(app._reg_res_names)
            name_chips_wrap.update()
        except Exception:
            app.render()

    def _on_count(e):
        v = (count_field.value or "").strip()
        app._reg_res_count = int(v) if v.isdigit() and int(v) > 0 else None
        app._reg_export_msg = None
        if app._reg_res_count:
            app._reg_count_invalid = False
        new_mismatch = bool(app._reg_res_count is not None and app._reg_res_names
                            and app._reg_res_count != len(app._reg_res_names))
        count_field.border_color = T.RED if new_mismatch else T.BORDER
        try:
            count_field.update()
        except Exception:
            pass

    # Mutable refs so _calculate can update these widgets in-place.
    # They are populated after the layout code below — Python closures capture
    # by reference so mutations made later are visible here.
    calc_note_text = ft.Text("", size=12, color=T.AMBER, weight=ft.FontWeight.W_500,
                             expand=True)
    calc_note_wrap = ft.Container(
        ft.Row([ft.Icon(ft.Icons.INFO_OUTLINE, size=15, color=T.AMBER), calc_note_text],
               spacing=8),
        padding=10, bgcolor=T.AMBER_SOFT, border_radius=T.R,
        border=ft.Border.all(1, "#EAD9A8"), margin=ft.Margin.only(top=10),
        visible=bool(app._reg_calc_msg))
    if app._reg_calc_msg:
        calc_note_text.value = app._reg_calc_msg
    # calc_btn_ref is set after primary_btn() is called below; use a list cell
    # as a mutable reference so the closure can reach the button.
    _calc_btn_cell = [None]
    _gen_spinner_cell = [None]

    def _get_calc_btn():
        return _calc_btn_cell[0]

    def _calculate(e):
        if getattr(app, "readonly", False):
            return app._toast(strings.t("reg_ro_generate"))
        # Don't let two plans generate at once — running both starves Python's GIL
        # and makes every render freeze for tens of seconds (see qa_perf.log).
        if app._cp_busy or app._cp_stories_loading:
            app._err(strings.t("reg_sprint_working"))
            return
        if getattr(app, "_auto_running", False):
            app._err(strings.t("reg_automation_running"))
            return
        # Commit the count field's CURRENT text before validating — on mobile a
        # button tap doesn't reliably blur the field, so _on_count may not have
        # fired and app._reg_res_count would be stale/None, wrongly failing the
        # "Enter the resource count" check and then wiping the typed value on the
        # re-render. Read straight from the field instead.
        try:
            _cv = (count_field.value or "").strip()
            if _cv.isdigit() and int(_cv) > 0:
                app._reg_res_count = int(_cv)
                app._reg_count_invalid = False
        except Exception:
            pass
        if not app._reg_plans_selected:
            app._reg_calc_msg = "Add at least one test plan first so effort can be " \
                                "read from its existing test cases."
            app._reg_plan_invalid = True
            app.render()   # repaint so the test-plan picker turns red
            return
        if not app._reg_selected:
            app._reg_calc_msg = "Add at least one story."
            app._reg_story_invalid = True
            app.render()   # repaint so the stories picker turns red
            return
        if not app._reg_res_count:
            app._reg_calc_msg = "Enter the resource count."
            app._reg_count_invalid = True
            app.render()   # repaint so the count field turns red
            return
        if not app._reg_res_names:
            app._reg_calc_msg = "Add at least one resource name."
            app._reg_res_invalid = True
            app.render()   # repaint so the resource field turns red
            return
        if app._reg_res_count != len(app._reg_res_names):
            app._reg_calc_msg = (f"Resource count ({app._reg_res_count}) must match the "
                                 f"number of names added ({len(app._reg_res_names)}).")
            app._reg_count_invalid = True
            app._reg_res_invalid = True
            app.render()   # repaint so both fields turn red
            return
        app._reg_busy = True
        app._reg_calc_msg = app._reg_export_msg = None
        app._reg_plan_invalid = False
        app._reg_story_invalid = False
        app._reg_count_invalid = False
        app._reg_res_invalid = False
        # Collapse the story picker if it's still open — selection is done once
        # Generate is clicked. _checkbox_multiselect's own comment documents why
        # this matters: it eagerly materializes ONE CONTROL-SET PER OPTION while
        # its panel is open (441 checkbox rows here), and visible=is_open only
        # HIDES that subtree — it stays mounted in the page tree either way.
        # That's what's behind "first click after the table draws takes 3-4s,
        # then it's fast": every update/redraw after the table appears (Prev/
        # Next, collapsing a feature, even switching screens) has to have the
        # client (Flutter) reconcile around that huge hidden subtree until it's
        # painted once — a cost the Python-side _perf() timers can't see at all,
        # since they only measure the server-side call, not client paint time.
        # Collapsing it now, before results even exist, keeps it out of the
        # tree entirely (lazy-build skips it while closed) instead of letting it
        # sit there dragging down every later interaction.
        if app._reg_story_open:
            app._reg_story_open = False
            _sync_sp = getattr(app, "_sync_reg_story_cell", None)
            if callable(_sync_sp):
                try:
                    _sync_sp()
                except Exception:
                    pass
        # In-place busy-flip — deliberately NOT a full app.render(). Two earlier
        # fixes for the scroll-jump on this button (an extra scroll-retry, then
        # a key-based scroll_to anchor) both failed; qa_perf_installed.log
        # finally showed why. A full render() here used to briefly SHRINK the
        # page to the tiny spinner/skeleton placeholder, and that transient
        # shrink clamps the scroll position, which fires on_scroll and
        # overwrites app._scroll_offset with the smaller clamped value. When
        # the real (tall) table then rendered at completion, _restore_scroll()
        # faithfully restored that now-wrong smaller offset — a real,
        # reproducible jump every time. (The key-based anchor never had a
        # chance either: the log shows Flet 0.85.3's ScrollableControl
        # .scroll_to() raises "got an unexpected keyword argument 'key'" —
        # every _scroll_to_key call was a silent no-op.)
        # Fix: never shrink the page on click. Leave the previous table
        # exactly where it is, just flip the button/note/spinner in place —
        # app._scroll_offset is never touched, so nothing to restore later.
        try:
            calc_btn.opacity = 0.45
            calc_btn.shadow = None
            calc_btn.on_click = None
            calc_btn.content.controls[-1].value = strings.t("reg_generating")
            calc_btn.update()
        except Exception:
            pass
        try:
            regen_btn.disabled = True
            regen_btn.on_click = None
            regen_btn.update()
        except Exception:
            pass
        try:
            calc_note_wrap.visible = False
            calc_note_wrap.update()
        except Exception:
            pass
        try:
            gen_spinner.visible = True
            gen_spinner.update()
        except Exception:
            pass

        def _work():
            _phases = {}

            def _progress(done, total, phase="count"):
                # Live feedback: text + a real bar. Finding each story's
                # test-case folder is the first half, counting the cases the
                # second, so the bar moves through both. Throttled by
                # _count_cases.
                f = (done / total) if total else 1.0
                store = backend_setup.case_store_label(app)
                if phase == "linked":
                    # Linked-test count (Jira + Zephyr) is the main work here.
                    _phases["linked"] = True
                    frac = 0.8 * f
                    text = strings.t("reg_counting_linked", done=done, total=total, store=store)
                elif phase == "estimate":
                    frac = None
                    text = strings.t("reg_estimating", n=total)
                elif _phases.get("linked"):
                    # Folder fallback for stories with no linked tests.
                    frac = (0.8 + 0.05 * f) if phase == "find" else (0.85 + 0.1 * f)
                    text = (strings.t("reg_finding_suites", done=done, total=total, store=store)
                            if phase == "find" else
                            strings.t("reg_counting", done=done, total=total))
                else:
                    frac = 0.5 * f if phase == "find" else 0.5 + 0.5 * f
                    if phase == "find" and done < total:
                        frac = None        # one bulk lookup: a moving bar
                    text = (strings.t("reg_finding_suites", done=done, total=total, store=store)
                            if phase == "find" else
                            strings.t("reg_counting", done=done, total=total))

                def _upd():
                    sp = getattr(app, "_reg_gen_spinner", None)   # the on-screen one
                    if sp is None:
                        return
                    try:
                        lbl, bar = getattr(app, "_reg_gen_parts", (None, None))
                        if lbl is not None:
                            lbl.value = text
                        if bar is not None:
                            bar.value = frac
                        sp.visible = True
                        sp.update()
                    except Exception:
                        pass
                app.ui_safe(_upd)
            try:
                rows = build_rows(app, app._reg_selected, progress=_progress)
            except Exception as ex:
                rows = []
                app._reg_calc_msg = f"Couldn't read plan: {ex}"
            app._reg_selected_rows = rows
            app._reg_busy = False
            # Only repaint if still on the Regression screen — otherwise this
            # background completion forces a heavy render of whatever screen the
            # user navigated to (reads as a freeze).
            if getattr(app, "active", None) == "regression":
                # This is THE genuinely slow render (fresh results table +
                # KPI + workload for 400+ stories, 0.5-3s+ depending on
                # machine/cache — see qa_perf_installed.log). No extra
                # scroll-restore call needed: the busy-flip above no longer
                # shrinks the page (see the comment at the top of
                # _calculate), so app._scroll_offset was never clobbered by a
                # transient clamp. The existing offset-based _restore_scroll()
                # — invoked automatically at the end of every render() —
                # lands back in the right place on its own.
                _reg_render_with_overlay(app)
        threading.Thread(target=_work, daemon=True).start()

    def _regenerate(e):
        if getattr(app, "readonly", False):
            return app._toast(strings.t("reg_ro_regenerate"))
        # Force-refresh: drop the cached suite maps, counts and metadata so the plan
        # is rebuilt from a fresh Azure pull — this is how new test cases in existing
        # suites (and changed priorities/states) get reflected. We KEEP the feature
        # caches (_reg_story_features / _reg_feature_name_cache): feature names rarely
        # change, and re-resolving them on every regenerate is what made it slow and
        # briefly drop the grouping. (Use Settings → Clear caches for a full reset.)
        for _attr in ("_reg_case_count_cache", "_reg_meta_cache", "_reg_suite_cache",
                      "_story_dto_cache"):
            try:
                setattr(app, _attr, {})
            except Exception:
                pass
        # Mark this backend+project's cache as already "loaded" (now empty) so
        # the generate doesn't re-warm it from the stale disk copy. build_rows
        # will refetch and then _cache_save() overwrites disk with fresh data.
        # MUST use _cache_key(app), not the bare project: _cache_load compares
        # against that exact key, so a bare project name would never match and
        # the disk copy would be re-loaded straight over the caches we just
        # cleared — silently turning Regenerate back into a cache hit.
        app._reg_cache_loaded_project = _cache_key(app)
        _calculate(e)

    def _do_export_to(fmt, dest=None):
        try:
            path = EXPORTERS[fmt](app)
        except ImportError:
            app._reg_export_msg = ("err", f"{fmt.upper()} needs {_MISSING_DEP.get(fmt, fmt)}")
            return None
        except Exception as ex:
            import traceback as _tb
            _perf_log(f"export {fmt} FAILED (build):\n{_tb.format_exc()}")
            app._reg_export_msg = ("err", f"Export failed: {ex}")
            return None
        if dest:
            if not dest.lower().endswith("." + fmt):
                dest += "." + fmt
            try:
                import shutil
                if os.path.abspath(dest) != os.path.abspath(path):
                    shutil.move(path, dest)
                path = dest
            except Exception as ex:
                import traceback as _tb
                _perf_log(f"export {fmt} FAILED (save to {dest}):\n{_tb.format_exc()}")
                app._reg_export_msg = ("err", f"Couldn't save there: {ex}")
                return None
        try:
            import platform_caps as _pc
            if _pc.needs_download():
                # Popup to name the file + start the download/save (no Explorer
                # on a phone) — must run on the UI thread.
                app.ui_safe(lambda p=path, f=fmt: app._mobile_download_popup(
                    p, f"{f.upper()} export ready"))
                app._reg_export_msg = ("ok", f"{fmt.upper()} ready — tap Download to save it.")
            else:
                _pc.open_folder(os.path.dirname(path))
                app._reg_export_msg = ("ok", f"Saved {fmt.upper()}: {path}")
        except Exception:
            app._reg_export_msg = ("ok", f"Saved {fmt.upper()}: {path}")
        return path

    # Mutable status ref for in-place export/email banner updates.
    _status_cell = [None]   # [0] = ft.Container ref once results card is built

    def _set_status(kind, text):
        app._reg_export_msg = (kind, text)
        sc = _status_cell[0]
        if sc is None:
            app.ui_safe(app.render); return
        ok = (kind == "ok")
        sc.bgcolor = T.GREEN_SOFT if ok else T.RED_SOFT
        sc.visible = True
        try:
            row = sc.content
            row.controls[0].name = (ft.Icons.CHECK_CIRCLE if ok
                                    else ft.Icons.ERROR_OUTLINE)
            row.controls[0].color = T.GREEN if ok else T.RED
            row.controls[1].value = text
            row.controls[1].color = T.GREEN if ok else T.RED
            sc.update()
        except Exception:
            app.ui_safe(app.render)

    def _export(fmt):
        def _do(e):
            if not app._reg_selected_rows:
                app._err(strings.t("reg_calc_first"))
                return

            def _selected(dest):
                def work():
                    _do_export_to(fmt, dest)
                    msg = app._reg_export_msg
                    if msg:
                        app.ui_safe(lambda m=msg: (app._toast(m[1]) if m[0] == "ok"
                                                   else app._err(m[1])))
                threading.Thread(target=work, daemon=True).start()

            image_assets.choose_save_path(
                app, strings.t("reg_save_dialog_title"), _stamp(app) + "." + fmt,
                [fmt], _selected,
                lambda: app._err(strings.t("file_picker_unavailable")))
        return _do

    def _email(e):
        if getattr(app, "_reg_emailing", False):
            app._toast(strings.t("reg_already_sending"))
            return
        if not app._reg_selected_rows:
            app._err(strings.t("reg_calc_first"))
            return
        to = [a.strip() for a in re.split(r"[,\s;]+", (app._reg_email_to or ""))
              if a.strip()]
        if not to:
            app._err(strings.t("reg_enter_recipient"))
            return
        if not (E.ensure_sender_creds() if hasattr(E, "ensure_sender_creds")
                else E.GMAIL_APP_PASS):
            app._err(strings.t("reg_no_gmail_pw"))
            return
        app._reg_email_to = ", ".join(to)
        app._reg_emailing = True
        app._reg_export_msg = None
        app._toast(strings.t("reg_sending_regression"))
        _b = getattr(app, "_reg_send_btn", None)   # grey the button IN PLACE (no full render)
        if _b is not None:
            try: _b.disabled = True; _b.opacity = 0.55; _b.update()
            except Exception: pass

        def work():
            try:
                d = plan_payload(app)
                # The mail report shows only the sprint number, not the long
                # "<Project>_Sprint N" test-plan name. This was previously a
                # plain ", ".join(...) — which silently UNDID plan_payload()'s
                # _sprint_range_label() compression right before the subject/
                # body were built, so a multi-sprint plan's email still listed
                # every sprint ("Sprint 1, Sprint 2, ... Sprint 22") even
                # though the fix was already in plan_payload(). Routed through
                # _sprint_range_label() here too so the email actually gets
                # "Sprint 1 to Sprint 22".
                trimmed = _sprint_range_label([
                    (_sprint_num(p.get("name") or p.get("sprint") or "")
                     or (p.get("name") or "").strip())
                    for p in (app._reg_plans_selected or [])])
                if trimmed:
                    d["plan_name"] = trimmed
                # Auto-attach the Excel plan (primary) alongside the Word doc.
                attach = []
                for _exp in (export_xlsx, export_docx):
                    try:
                        attach.append(_exp(app))
                    except Exception:
                        pass
                subj = f"Regression Test Plan — {d['plan_name'] or d['project']}"
                ok, err = E.send_report(to, subj, _plan_html(d), attachments=attach)
                kind = "ok" if ok else "err"
                text = strings.t("reg_emailed_to", to=', '.join(to)) if ok else (err or strings.t("reg_email_failed"))
            except Exception as ex:
                kind, text = "err", f"Email failed: {ex}"
            app._reg_emailing = False
            def _fin():
                _b2 = getattr(app, "_reg_send_btn", None)   # re-enable IN PLACE
                if _b2 is not None:
                    try: _b2.disabled = False; _b2.opacity = 1.0; _b2.update()
                    except Exception: pass
                app._toast(text) if kind == "ok" else app._err(text)
            app.ui_safe(_fin)
        threading.Thread(target=work, daemon=True).start()

    # ── validation ──
    names = app._reg_res_names
    count = app._reg_res_count
    mismatch = bool(count is not None and names and count != len(names))

    def _txt(s, **kw):
        kw.setdefault("size", 12)
        return ft.Text(s, **kw)

    # ── Card 1: source + stories ──
    # ── Test plans: checkbox multiselect with Select all ──
    def _toggle_plan(key, checked):
        pid = int(key)
        ids = [p["id"] for p in app._reg_plans_selected]
        if checked and pid not in ids:
            name = next((p["name"] for p in (app._plans or []) if p["id"] == pid), str(pid))
            app._reg_plans_selected.append({"id": pid, "name": name})
        elif not checked:
            app._reg_plans_selected = [p for p in app._reg_plans_selected if p["id"] != pid]
            app._reg_selected = [s for s in app._reg_selected if s.get("plan_id") != pid]
        app.plan_id = (app._reg_plans_selected[0]["id"] if app._reg_plans_selected else None)
        app.plan_name = (app._reg_plans_selected[0]["name"] if app._reg_plans_selected else "")
        app._reg_selected_rows = []
        app._reg_export_msg = app._reg_calc_msg = None
        if app._reg_plans_selected:
            app._reg_plan_invalid = False
        _reload_plan_stories(app)

    def _all_plans(checked):
        app._reg_plans_selected = ([{"id": p["id"], "name": p["name"]}
                                    for p in (app._plans or [])] if checked else [])
        if not checked:
            app._reg_selected = []
        app.plan_id = (app._reg_plans_selected[0]["id"] if app._reg_plans_selected else None)
        app.plan_name = (app._reg_plans_selected[0]["name"] if app._reg_plans_selected else "")
        app._reg_selected_rows = []
        app._reg_export_msg = app._reg_calc_msg = None
        if app._reg_plans_selected:
            app._reg_plan_invalid = False
        _reload_plan_stories(app)

    def _open_plans():
        was = app._reg_plan_open
        app._reg_plan_open = not was
        app._reg_story_open = False
        # On CLOSE, flush any repaint deferred while the panel was open.
        if was and not app._reg_plan_open:
            app._flush_deferred_render()

    plan_picker = (
        _loading_field(strings.t("reg_loading_test_plans"))
        if app._reg_plans_loading else
        _checkbox_multiselect(
            [(str(p["id"]), f"[{p['id']}] {p['name']}") for p in (app._plans or [])],
            [str(p["id"]) for p in app._reg_plans_selected],
            _toggle_plan, _all_plans, is_open=app._reg_plan_open, on_open=_open_plans,
            placeholder=strings.t("reg_select_test_plans"), height=200,
            empty=strings.t("reg_no_test_plans"),
            page=app.page, app=app, sync_key="reg_plans",
            invalid=getattr(app, "_reg_plan_invalid", False)))

    # ── Stories: checkbox multiselect with Select all ──
    def _toggle_story(key, checked):
        # `key` is str(s["id"]). Recover the story's REAL id so its type is
        # preserved: int work-item id on Azure, string issue KEY ("SCRUM-1") on
        # Jira/Xray. int(key) threw on Jira keys, so the click never landed in
        # _reg_selected — leaving "0 stories selected" and Generate disabled on
        # every non-Azure backend. Matches _all_stories, which appends s["id"]
        # verbatim.
        src = next((s for s in app._reg_plan_stories if str(s["id"]) == key), None)
        sid = src["id"] if src else key
        ids = [s["id"] for s in app._reg_selected]
        if checked and sid not in ids:
            if src:
                app._reg_selected.append({"id": sid, "title": src.get("title", ""),
                                          "plan_id": src.get("plan_id")})
        elif not checked:
            app._reg_selected = [s for s in app._reg_selected if str(s["id"]) != key]
        app._reg_selected_rows = []
        app._reg_export_msg = app._reg_calc_msg = None
        if app._reg_selected:
            app._reg_story_invalid = False
        _fn = getattr(app, "_reg_refresh_story_ext", None)
        if callable(_fn):
            _fn()                       # keep chips + "N stories selected" in sync

    def _all_stories(checked):
        if checked:
            have = {s["id"] for s in app._reg_selected}
            for s in app._reg_plan_stories:
                if s["id"] not in have:
                    app._reg_selected.append({"id": s["id"], "title": s.get("title", ""),
                                              "plan_id": s.get("plan_id")})
        else:
            app._reg_selected = []
        app._reg_selected_rows = []
        app._reg_export_msg = app._reg_calc_msg = None
        if app._reg_selected:
            app._reg_story_invalid = False
        _fn = getattr(app, "_reg_refresh_story_ext", None)
        if callable(_fn):
            _fn()                       # keep chips + "N stories selected" in sync

    def _open_stories():
        app._reg_story_open = not app._reg_story_open
        app._reg_plan_open = False
        # flag synced; in-place toggle handled by the component itself

    _have_plans = bool(app._reg_plans_selected)

    def _disabled_field(text):
        # mirrors the closed dropdown field so the Stories control keeps its
        # border/placeholder even before a plan is chosen.
        return ft.Container(
            ft.Row([ft.Text(text, size=13, color=T.INK_3, expand=True),
                    ft.Icon(ft.Icons.KEYBOARD_ARROW_DOWN, size=20, color=T.INK_3)],
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.symmetric(vertical=12, horizontal=12),
            bgcolor=T.CARD, border=ft.Border.all(1, T.BORDER), border_radius=T.R)

    # Dynamic cell (same pattern as Setup's story picker — DEV_ROADMAP cont'd
    # #22/#23): a stable Container whose .content gets swapped + .update()-ed
    # directly, so _reload_plan_stories' background completion can reflect
    # "stories loaded" without a full app.render() rebuilding cards 2/3, the
    # table, KPIs, etc. just to show a story count. Re-reads app state fresh
    # every call — no stale closures.
    def _build_reg_story_picker():
        if app._reg_stories_loading:
            return _loading_field(strings.t("reg_loading_stories"))
        if not bool(app._reg_plans_selected):
            return _disabled_field(strings.t("reg_select_plan_first"))
        return _checkbox_multiselect(
            [(str(s["id"]),
              (f"[{s['sprint']}] " if s.get("sprint") else "")
              + f"[{s['id']}] {(s['title'] or '')[:60]}")
             for s in app._reg_plan_stories],
            [str(s["id"]) for s in app._reg_selected],
            _toggle_story, _all_stories, is_open=app._reg_story_open, on_open=_open_stories,
            placeholder=strings.t("reg_select_stories"), height=260,
            empty=strings.t("reg_no_stories_plans"),
            page=app.page, app=app, sync_key="reg_stories",
            invalid=getattr(app, "_reg_story_invalid", False))

    _reg_story_cell = ft.Container(_build_reg_story_picker())
    story_picker = _reg_story_cell   # unchanged downstream — still embedded as before

    def _sync_reg_story_cell():
        try:
            _reg_story_cell.content = _build_reg_story_picker()
            _reg_story_cell.update()
        except Exception:
            app.render()
    app._sync_reg_story_cell = _sync_reg_story_cell

    def _chip(label, on_close):
        return ft.Container(
            ft.Row([ft.Text(label, size=12, weight=ft.FontWeight.BOLD,
                            color=T.VIOLET_INK, font_family=T.F_MONO),
                    ft.GestureDetector(
                        content=ft.Icon(ft.Icons.CLOSE, size=12, color=T.VIOLET_INK),
                        on_tap=on_close, mouse_cursor=ft.MouseCursor.CLICK)],
                   spacing=5, tight=True),
            padding=ft.Padding.only(left=10, right=7, top=5, bottom=5),
            bgcolor=T.VIOLET_SOFT, border_radius=T.R_SM,
            border=ft.Border.all(1, "#D9D2FF"),
            on_hover=_chip_hover, animate_scale=120)

    def _plan_chip_label(p):
        # Show ONLY the sprint number; fall back to iteration tail or id so a
        # chip never renders blank.
        return (_sprint_num(p.get("sprint") or "") or _sprint_num(p.get("name") or "")
                or (p.get("sprint") or "").strip() or f"[{p['id']}]")

    _plan_chip_list = [_chip(_plan_chip_label(p), (lambda e, x=p["id"]: _remove_plan(x)))
                       for p in app._reg_plans_selected]
    if len(_plan_chip_list) > 1:
        _plan_chip_list.append(_clear_chip(lambda e: _all_plans(False)))
    plan_chips = ft.Row(_plan_chip_list, wrap=True, spacing=6, run_spacing=6)

    _STORY_CHIP_CAP = 40

    def _clear_stories(e=None):
        app._reg_selected = []
        app._reg_selected_rows = []
        app._reg_export_msg = app._reg_calc_msg = None
        app.render()

    def _story_chip_controls():
        sel = app._reg_selected
        ctrls = [_chip(str(s["id"]), (lambda e, x=s["id"]: _remove_story(x)))
                 for s in sel[:_STORY_CHIP_CAP]]
        if len(sel) > _STORY_CHIP_CAP:
            ctrls.append(ft.Container(
                ft.Text(strings.t("reg_more_count", n=len(sel) - _STORY_CHIP_CAP), size=12,
                        weight=ft.FontWeight.BOLD, color=T.INK_3),
                padding=ft.Padding.only(left=10, right=10, top=5, bottom=5),
                bgcolor=T.CARD_2, border_radius=T.R_SM))
        if len(sel) > 1:
            ctrls.append(_clear_chip(_clear_stories))
        return ctrls

    story_chips = ft.Row(_story_chip_controls(), wrap=True, spacing=6, run_spacing=6)
    story_chips_wrap = ft.Container(story_chips, padding=ft.Padding.only(top=10),
                                    visible=bool(app._reg_selected))
    story_count_text = ft.Text(strings.t("reg_stories_selected", n=len(app._reg_selected)), size=11,
                               color=T.INK_3, weight=ft.FontWeight.BOLD)

    def _refresh_story_externals():
        # the multiselect updates its own header in place but never re-renders, so
        # these external controls must be patched here or they go stale (the
        # "53 vs 433" mismatch). We also re-evaluate the Generate button's enabled
        # state here, otherwise it stays disabled after an in-place story pick.
        try:
            story_chips.controls = _story_chip_controls()
            story_chips_wrap.visible = bool(app._reg_selected)
            story_count_text.value = strings.t("reg_stories_selected", n=len(app._reg_selected))
            story_chips.update(); story_chips_wrap.update(); story_count_text.update()
        except Exception:
            try:
                app.render()
            except Exception:
                pass
        cb = _calc_btn_cell[0]
        if cb is not None:
            should = bool(app._reg_selected) and not app._reg_busy \
                and not getattr(app, "readonly", False)
            try:
                cb.opacity = 1.0 if should else 0.45
                cb.on_click = _calculate if should else None
                cb.update()
            except Exception:
                pass
    app._reg_refresh_story_ext = _refresh_story_externals

    card1 = card(ft.Column([
        sec_head("1", strings.t("reg_source_stories")),
        ft.Container(height=10),
        ft.Column([field_label(strings.t("reg_test_plans"), req=True), plan_picker], spacing=6),
        ft.Container(plan_chips, padding=ft.Padding.only(top=10),
                     visible=bool(app._reg_plans_selected)),
        ft.Text(f"{len(app._reg_plans_selected)} plan(s) selected", size=11,
                color=T.INK_3, weight=ft.FontWeight.BOLD,
                visible=bool(app._reg_plans_selected)),
        ft.Container(height=14),
        ft.Column([field_label(strings.t("reg_stories"), req=True), story_picker], spacing=6),
        story_chips_wrap,
        story_count_text,
    ], spacing=0))

    # ── Card 2: resources ──
    count_field = ft.TextField(
        value=("" if count is None else str(count)), hint_text=strings.t("reg_eg_3"),
        keyboard_type=ft.KeyboardType.NUMBER, on_blur=_on_count, on_submit=_on_count,
        input_filter=_digits_only(),
        width=92, text_size=13,
        border_color=(T.RED if (mismatch or getattr(app, "_reg_count_invalid", False))
                      else T.BORDER), focused_border_color=T.VIOLET,
        border_radius=T.R,
        content_padding=ft.Padding.symmetric(vertical=12, horizontal=10))
    name_field = ft.TextField(
        hint_text=strings.t("reg_type_name"), on_submit=_add_name, on_blur=_add_name,
        expand=True, text_size=13,
        border_color=(T.RED if getattr(app, "_reg_res_invalid", False) else T.BORDER),
        focused_border_color=T.VIOLET,
        border_radius=T.R,
        content_padding=ft.Padding.symmetric(vertical=12, horizontal=10))
    def _res_chip(nm, on_close):
        init, col = _av(nm)
        return ft.Container(
            ft.Row([
                ft.Container(ft.Text(init, size=10, weight=ft.FontWeight.BOLD,
                                     color="#FFFFFF"),
                             width=20, height=20, bgcolor=col, border_radius=20,
                             alignment=ft.Alignment.CENTER),
                ft.Text(nm, size=12.5, weight=ft.FontWeight.BOLD, color=T.INK),
                ft.GestureDetector(
                    content=ft.Icon(ft.Icons.CLOSE, size=12, color=T.INK_3),
                    on_tap=on_close, mouse_cursor=ft.MouseCursor.CLICK)],
               spacing=7, tight=True),
            padding=ft.Padding.only(left=5, right=9, top=4, bottom=4),
            bgcolor=T.CARD_2, border_radius=999,
            border=ft.Border.all(1, T.BORDER_2),
            on_hover=_chip_hover, animate_scale=120)

    name_chips = ft.Row(
        [_res_chip(n, (lambda e, x=n: _remove_name(x))) for n in app._reg_res_names],
        wrap=True, spacing=8, run_spacing=8)
    name_chips_wrap = ft.Container(name_chips, padding=ft.Padding.only(top=10),
                                   visible=bool(app._reg_res_names))

    warn = ft.Container()
    if mismatch:
        more = strings.t("reg_more_names") if len(names) > count else \
               strings.t("reg_fewer_names")
        warn = ft.Container(
            ft.Row([ft.Icon(ft.Icons.WARNING_AMBER, size=15, color=T.AMBER),
                    ft.Text(f"You set {count} resource(s) but added {len(names)} "
                            f"name(s) — {more}. Match them to export.",
                            size=12, color=T.AMBER, weight=ft.FontWeight.W_500,
                            expand=True)], spacing=8),
            padding=10, bgcolor=T.AMBER_SOFT, border_radius=T.R,
            border=ft.Border.all(1, "#EAD9A8"), margin=ft.Margin.only(top=10))

    card2 = card(ft.Column([
        sec_head("2", strings.t("reg_resources")),
        ft.Container(height=10),
        ft.Row([
            ft.Column([field_label(strings.t("reg_count"), req=True), hover_field(count_field)],
                      spacing=6, tight=True),
            ft.Column([field_label(strings.t("reg_add_name"), req=True),
                       ft.Row([hover_field(name_field),
                               green_btn(strings.t("reg_add"), icon=ft.Icons.ADD,
                                         on_click=_add_name)], spacing=8)],
                      spacing=6, expand=True),
        ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.START),
        ft.Container(name_chips_wrap, padding=ft.Padding.only(top=0),
                     visible=True),
        warn,
    ], spacing=0))

    # ── Card 3: effort model ──
    # Section 3 toggle: checked (default) computes hours/days from each story's
    # existing test cases and balances resources by effort — same behavior as
    # before this toggle existed. Unchecked skips the test-case counting
    # entirely (the single slowest part of Generate on a large plan — see
    # build_rows() below and DEV_ROADMAP) and just splits stories evenly by
    # count. assign_resources() already has a "0-hour -> spread by headcount"
    # branch, so no separate distribution code path was needed.
    # Dynamic cell (same pattern as the Setup/Regression story pickers — see
    # DEV_ROADMAP cont'd #22/#23): a stable Container whose .content gets
    # swapped + .update()-ed directly, so flipping this switch doesn't need a
    # full app.render(). That matters here specifically because a full render
    # is exactly the Generate-button bug class (cont'd #21): this toggle
    # changes card3's own height a LOT (the "on" body has the formula pills +
    # priority-weight row + example; "off" is one short note), and a full
    # render's resulting shrink/grow clamps the scroll position and corrupts
    # app._scroll_offset before the restore runs — the toggle would jump the
    # scroll for the exact same underlying reason Generate used to.
    def _build_card3_body():
        # Same info-box style as Sprint Plan's "Estimates are complexity-based"
        # card (violet-soft background, thin violet border, AUTO_GRAPH icon) —
        # the Switch is the one interactive addition, since this box doubles
        # as the toggle itself.
        effort_header = ft.Container(
            ft.Row([
                ft.Switch(value=app._reg_effort_mode, active_color=T.VIOLET,
                         on_change=_toggle_effort_mode,
                         disabled=getattr(app, "readonly", False)),
                ft.Icon(ft.Icons.AUTO_GRAPH, size=16, color=T.VIOLET_INK),
                ft.Column([
                    ft.Text(strings.t("reg_calc_effort_hours"), size=11.5,
                            weight=ft.FontWeight.BOLD, color=T.VIOLET_INK),
                    _txt(
                        strings.t("reg_effort_toggle_note", hours=WORK_DAY_HOURS, store=backend_setup.case_store_label(app)),
                        color=T.INK_2, size=11.5, no_wrap=False),
                ], spacing=2, tight=True, expand=True),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.START),
            expand=True, padding=12,
            bgcolor=getattr(T, "VIOLET_SOFT", T.CARD_2), border_radius=T.R,
            border=ft.Border.all(1, "#D9D2FF"))

        if app._reg_effort_mode:
            return [
                effort_header,
                ft.Container(height=14),
                ft.Container(
                    ft.Row([
                        _pill(strings.t("reg_pill_test_cases"), T.INK_2, T.CARD_2),
                        ft.Text("×", size=14, color=T.INK_3, weight=ft.FontWeight.BOLD),
                        _pill(f"{AVG_MINUTES_PER_CASE} min", T.INK_2, T.CARD_2),
                        ft.Text("×", size=14, color=T.INK_3, weight=ft.FontWeight.BOLD),
                        _pill(strings.t("reg_pill_priority_weight"), T.VIOLET_INK, T.VIOLET_SOFT),
                        ft.Text("=", size=14, color=T.INK_3, weight=ft.FontWeight.BOLD),
                        _pill(strings.t("reg_pill_estimated_hours"), T.GREEN, T.GREEN_SOFT),
                    ], spacing=8, wrap=True), padding=ft.Padding.only(bottom=12)),
                ft.Text(strings.t("reg_priority_weight", store=backend_setup.story_store_label(app)),
                        size=12, color=T.INK_2, weight=ft.FontWeight.W_500),
                ft.Container(height=8),
                ft.Row([_pill("P1 ×1.30", T.RED, T.RED_SOFT),
                        _pill("P2 ×1.15", T.AMBER, T.AMBER_SOFT),
                        _pill("P3 ×1.00", T.INK_2, T.CARD_2),
                        _pill("P4 ×0.90", T.GREEN, T.GREEN_SOFT)], spacing=8, wrap=True),
                ft.Container(height=10),
                ft.Text(f"Example: a P1 story with 33 cases  →  33 × "
                        f"{AVG_MINUTES_PER_CASE} min × 1.30 ≈ 5.7 h ≈ "
                        f"{round(5.7 / WORK_DAY_HOURS, 2)} d (1 workday = "
                        f"{WORK_DAY_HOURS}h).", size=11.5, color=T.INK_3,
                        weight=ft.FontWeight.W_500),
                ft.Container(height=6),
                ft.Text(strings.t("reg_est_explain", words=EST_UNITS_PER_CASE,
                                  lo=EST_MIN_CASES, hi=EST_MAX_CASES),
                        size=11.5, color=T.AMBER, weight=ft.FontWeight.W_500),
            ]
        return [
            effort_header,
            ft.Container(height=14),
            ft.Container(
                ft.Row([ft.Icon(ft.Icons.INFO_OUTLINE, size=15, color=T.INK_3),
                        ft.Text(strings.t("reg_effort_off_note"), size=12, color=T.INK_2,
                                weight=ft.FontWeight.W_500, expand=True)],
                       spacing=8),
                padding=10, bgcolor=T.CARD_2, border_radius=T.R),
        ]

    # NOTE on ordering: _build_card3_body() references _toggle_effort_mode
    # (for the Switch's on_change), and _build_card3_body() gets CALLED
    # immediately below to construct _reg_card3_cell's initial content — so
    # _toggle_effort_mode must be a bound name in this scope BEFORE that first
    # call, not merely defined somewhere later in the function. (Referencing
    # a not-yet-executed def is fine for callbacks that only fire on a later
    # click, like calc_btn elsewhere in this file — it's only a problem when
    # the closure is invoked immediately, as it is here.) Hence this def comes
    # before _reg_card3_cell is built, even though _sync_card3_cell (which it
    # calls) is defined after — that's fine, since _toggle_effort_mode itself
    # is never invoked until the user actually flips the switch.
    def _toggle_effort_mode(e):
        if getattr(app, "readonly", False):
            return app._toast(strings.t("reg_ro_change"))
        app._reg_effort_mode = bool(e.control.value)
        # An existing plan reflects the OLD mode's hours/distribution — clear
        # it so the user regenerates under the new mode instead of seeing
        # numbers that no longer match the toggle. That does need a full
        # render (the whole results section appears/disappears — a genuinely
        # structural change, same as _clear_stories() elsewhere in this file).
        # With no existing plan (the common case — deciding the mode BEFORE
        # Generate), only this card's own body changed, so stay in place.
        had_results = bool(app._reg_selected_rows)
        if had_results:
            app._reg_selected_rows = []
            app._reg_calc_msg = ("Effort mode changed — click Generate again to "
                                 "rebuild the plan.")
            app.render()
        else:
            _sync_card3_cell()

    _reg_card3_cell = ft.Container(ft.Column(_build_card3_body(), spacing=0))

    def _sync_card3_cell():
        try:
            _reg_card3_cell.content = ft.Column(_build_card3_body(), spacing=0)
            _reg_card3_cell.update()
        except Exception:
            app.render()

    card3 = card(ft.Column(
        [sec_head("3", strings.t("reg_how_effort")), ft.Container(height=10),
         _reg_card3_cell], spacing=0))

    # ── results ──
    results = None
    # While (re)generating, don't build the old table — the body shows the
    # progress spinner + skeleton instead, then the fresh table on completion.
    if app._reg_selected_rows and not app._reg_busy:
        d = plan_payload(app)

        def _cell(w, content, expand=False):
            return ft.Container(content, width=(None if expand else w), expand=expand,
                                padding=ft.Padding.symmetric(vertical=0, horizontal=6),
                                alignment=ft.Alignment.CENTER_LEFT)

        def _hd(s, w, expand=False):
            return _cell(w, _txt(s, size=10.5, weight=ft.FontWeight.BOLD,
                                 color=T.INK_3), expand=expand)

        import platform_caps as _pc_rev
        _m_rev = _pc_rev.is_mobile()
        # TITLE fills the window on desktop; fixed width on mobile so it can't
        # collapse to 0 inside the sideways-scrolling table (below).
        _rev_title_w = 200 if _m_rev else 0
        header = ft.Container(
            ft.Row([ft.Container(width=34),
                    _hd(strings.t("reg_col_story"), 64), _hd(strings.t("reg_col_title"), _rev_title_w, expand=not _m_rev),
                    _hd(strings.t("reg_col_state"), 84),
                    _hd(strings.t("reg_col_pri"), 44), _hd(strings.t("reg_col_cases"), 52), _hd(strings.t("reg_col_hours"), 128),
                    _hd(strings.t("reg_col_assignee"), 140)], spacing=4),
            padding=ft.Padding.symmetric(vertical=9, horizontal=8), bgcolor=T.CARD_2,
            border=ft.Border.only(bottom=ft.BorderSide(1, T.BORDER)))

        maxh_story = max((x["hours"] for x in d["stories"]), default=0) or 1
        _eff = d.get("effort_mode", True)   # Section 3 toggle — see plan_payload()

        # Memoize rows by story id so collapse / page-flip reuse built controls.
        _reg_row_cache = {}

        def _story_row(s, i):
            bg = T.CARD if i % 2 == 0 else ft.Colors.with_opacity(0.5, T.BG)
            asg = s.get("assignee")
            asg_ctl = (ft.Row([_avatar(asg, 24),
                               _txt(asg, color=T.INK, weight=ft.FontWeight.W_500)],
                              spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
                       if asg else _txt("—", color=T.INK_3))
            if _eff:
                hours_ctl = ft.Row([
                    ft.Container(_bar(s["hours"] / maxh_story), width=70),
                    _txt(str(s["hours"]), color=T.INK, weight=ft.FontWeight.BOLD),
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
                cases_ctl = _txt(_cases_txt(s), color=(T.AMBER if s.get("cases_est") else T.INK_2),
                                 tooltip=(strings.t("reg_cases_est_tip") if s.get("cases_est") else None))
            else:
                # Effort mode off — cases weren't counted and hours are always
                # 0, so a dash reads clearer than a misleading "0".
                hours_ctl = _txt("—", color=T.INK_3)
                cases_ctl = _txt("—", color=T.INK_3)
            return ft.Container(
                ft.Row([
                    _cell(34, ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE, icon_size=18, icon_color=T.RED,
                        tooltip=strings.t("reg_remove_recalc"),
                        on_click=_delete_row(s["id"]), width=34, height=34,
                        style=ft.ButtonStyle(padding=ft.Padding.all(0),
                                             shape=ft.RoundedRectangleBorder(radius=8)))),
                    _cell(64, _id_link(app, s["id"], font_family=T.F_MONO,
                                       color=T.VIOLET_INK, weight=ft.FontWeight.BOLD)),
                    _cell(_rev_title_w, _txt(s["title"] or "—", color=T.INK, no_wrap=False),
                          expand=not _m_rev),
                    _cell(84, _state_pill(s["state"])),
                    _cell(44, _pri_pill(s["priority"])),
                    _cell(52, cases_ctl),
                    _cell(128, hours_ctl),
                    _cell(140, asg_ctl),
                ], spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(vertical=9, horizontal=8), bgcolor=bg)

        def _reg_row_for(s, i):
            c = _reg_row_cache.get(s["id"])
            if c is None:
                c = _story_row(s, i)
                _reg_row_cache[s["id"]] = c
            else:
                c.bgcolor = (T.CARD if i % 2 == 0
                             else ft.Colors.with_opacity(0.5, T.BG))   # keep zebra
            return c

        _PAGE = 25  # small page -> fast page.update() -> no event-loop freeze

        # In-place table update (collapse / page-flip):
        # Instead of full app.render() which rebuilds 800+ controls and blocks
        # Flet's event loop while Flutter re-renders, we rebuild only the table
        # body column and call table_body_col.update().  Keeps page.update() tiny.
        _group_rows = {}         # feature name -> its rows on the current page

        def _build_table_body():
            _all = d["stories"]
            _total = max(1, -(-len(_all) // _PAGE))
            _pg = max(0, min(getattr(app, "_reg_table_page", 0), _total - 1))
            _ps = _all[_pg * _PAGE: (_pg + 1) * _PAGE]

            from collections import OrderedDict as _OD
            _fg = _OD()
            for s in _ps:
                _fg.setdefault(s.get("feature_name") or "No Feature", []).append(s)

            rows = []
            _group_rows.clear()
            _ri = _pg * _PAGE
            _coll = getattr(app, "_reg_collapsed_features", set())
            for fname, fstories in _fg.items():
                _is_c = fname in _coll
                _fid = fstories[0].get("feature_id") if fstories else None
                _fl = f"[{_fid}]  " if _fid else ""

                def _make_tog(fn=fname):
                    def _h(e):
                        cf = set(getattr(app, "_reg_collapsed_features", set()))
                        opening = fn in cf
                        leaving = [] if opening else _group_rows.get(fn, [])
                        motion.fade_out(app, table_body_col, leaving)
                        cf.discard(fn) if opening else cf.add(fn)
                        app._reg_collapsed_features = cf
                        motion.restore(leaving)          # these rows are cached
                        _refresh_table(open_group=(fn if opening else None))
                    return _h

                rows.append(_feature_header(app, f"{_fl}{fname}", len(fstories),
                                            _is_c, _make_tog()))
                if not _is_c:
                    group = _group_rows[fname] = []
                    for s in fstories:
                        group.append(_reg_row_for(s, _ri))
                        _ri += 1
                    rows.extend(group)

            if _total > 1:
                def _go(delta, pg=_pg, tot=_total):
                    def _h2(e):
                        app._reg_table_page = max(0, min(pg + delta, tot - 1))
                        _refresh_table()
                    return _h2

                def _mk_pager():
                    # Above AND below the rows (see the Sprint Plan pager).
                    return ft.Container(ft.Row([
                        ghost_btn(strings.t("reg_prev"),
                                  on_click=(None if _pg == 0 else _go(-1))),
                        _txt(f"Page {_pg + 1} of {_total}  ·  "
                             f"rows {_pg*_PAGE+1}–{min((_pg+1)*_PAGE, len(_all))} "
                             f"of {len(_all)}",
                             size=12, color=T.INK_3),
                        ghost_btn(strings.t("reg_next"),
                                  on_click=(None if _pg >= _total - 1 else _go(1))),
                    ], alignment=ft.MainAxisAlignment.CENTER, spacing=16),
                        padding=ft.Padding.symmetric(vertical=8))
                return [_mk_pager()] + rows + [_mk_pager()]
            return rows

        table_body_col = ft.Column(_build_table_body(), spacing=0)

        def _refresh_table(open_group=None):
            """Swap table rows/pager in-place without a full page rebuild.
            Preserves the scroll position so collapse / page-flip never jumps."""
            _off = getattr(app, "_scroll_offset", 0) or 0
            try:
                with _perf("table.rebuild_rows"):
                    rows = _build_table_body()
                    entering = _group_rows.get(open_group, []) if open_group else []
                    motion.prepare(entering, dy=0.2)
                    table_body_col.controls = rows
                with _perf("table.flet_update"):
                    table_body_col.update()
                    motion.reveal(app, table_body_col, entering)
            except Exception:
                _perf_log("table.refresh FELL BACK to full render()")
                with _perf("table.full_render_fallback"):
                    app.render()
                return
            _keep_scroll(app, _off)

        # Mobile: scroll the whole table sideways (columns 34+64+200+84+44+52+
        # 128+140 + 7×4 spacing + 16 padding ≈ 790) so no column is crushed;
        # table_body_col stays a Column so its in-place .update() refresh works.
        _rev_tbl = ft.Column([header, table_body_col], spacing=0,
                             width=(790 if _m_rev else None))
        table = ft.Container(
            (ft.Row([_rev_tbl], scroll=ft.ScrollMode.AUTO, spacing=0)
             if _m_rev else _rev_tbl),
            border=ft.Border.all(1, T.BORDER), border_radius=T.R,
            clip_behavior=ft.ClipBehavior.HARD_EDGE)

        def _kpi_tiles_for(dd):
            # Section 3 toggle: with effort mode off, cases weren't counted and
            # hours are always 0 — a dash reads clearer than misleading zeros.
            # With it on, days show as a small caption under the hours (via
            # _kpi_tile's sub= param) instead of crammed onto the same line —
            # "591.46 h · 73.93d" was wrapping mid-number and looked cramped.
            _e = dd.get("effort_mode", True)
            cases_val = str(dd["total_cases"]) if _e else "—"
            cases_sub = (strings.t("reg_kpi_cases_est", n=dd.get("est_cases", 0),
                                   stories=dd.get("est_stories", 0))
                         if _e and dd.get("est_cases") else None)
            effort_val = f"{dd['total_hours']} h" if _e else "—"
            effort_sub = f"≈ {dd['total_days']} workdays" if _e else None
            person_val = f"{dd['hours_per_person']} h" if _e else "—"
            person_sub = f"≈ {dd['hours_per_person_days']} workdays" if _e else None
            return kpi_tiles_mobile([
                _kpi_tile(strings.t("reg_kpi_stories"), str(dd["total_stories"])),
                _kpi_tile(strings.t("reg_kpi_test_cases"), cases_val, sub=cases_sub),
                _kpi_tile(strings.t("reg_kpi_total_effort"), effort_val, T.VIOLET, sub=effort_sub),
                _kpi_tile(strings.t("reg_kpi_per_person"), person_val, T.GREEN, sub=person_sub),
            ])

        import platform_caps as _pc_sp
        # Column of paired Rows → exactly 2 tiles per line on mobile (see
        # kpi_pairs); a single equal-share Row on desktop.
        kpi_strip = ft.Column(kpi_pairs(_kpi_tiles_for(d)), spacing=10)

        def _mk_workload(_d):
            if not _d["workload"]:
                return None
            _e = _d.get("effort_mode", True)
            maxw = max((w["hours"] for w in _d["workload"]), default=0) or 1
            max_cnt = max((w["stories"] for w in _d["workload"]), default=0) or 1

            def _stat(label, value, color):
                return ft.Column([
                    ft.Text(label, size=9.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
                    ft.Text(value, size=16, weight=ft.FontWeight.BOLD, color=color,
                           font_family=T.F_MONO, no_wrap=True),
                ], spacing=1, tight=True)

            cards_wl = []
            for w in _d["workload"]:
                subtitle = (f"{w['stories']} stories · {w.get('cases', 0)} cases"
                           if _e else f"{w['stories']} stories")
                # Name row stands alone (no competing text squeezed beside it —
                # that's what made the avatar/name and hours/days wrap unevenly
                # against each other). Hours/days get their own labeled row
                # below instead of being crammed onto one mono-spaced line.
                stats = (ft.Row([_stat(strings.t("reg_stat_effort"), f"{w['hours']} h", T.INK),
                                 _stat(strings.t("reg_stat_days"), f"{w.get('days', 0)} d", T.VIOLET_INK)],
                                spacing=24)
                        if _e else
                        ft.Text("—", size=14, weight=ft.FontWeight.BOLD, color=T.INK_3))
                cards_wl.append(ft.Container(ft.Column([
                    ft.Row([_avatar(w["name"], 34),
                            ft.Column([_txt(w["name"], color=T.INK,
                                           weight=ft.FontWeight.BOLD, size=14),
                                      _txt(subtitle, color=T.INK_3, size=11)],
                                     spacing=1, tight=True, expand=True)],
                           spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.Container(height=14),
                    stats,
                    ft.Container(height=12),
                    _bar((w["hours"] / maxw) if _e else (w["stories"] / max_cnt),
                         T.VIOLET, 8),
                ], spacing=0), width=320, padding=16, bgcolor=T.CARD,
                    border=ft.Border.all(1, T.BORDER_2), border_radius=T.R))
            return ft.Column([
                ft.Container(height=16),
                ft.Text(strings.t("reg_resource_workload"), size=10.5, weight=ft.FontWeight.BOLD,
                        color=T.INK_3),
                ft.Container(height=10),
                ft.Row(cards_wl, spacing=12, wrap=True, run_spacing=12,
                       vertical_alignment=ft.CrossAxisAlignment.START)], spacing=0)

        # Holder so a row delete can refresh the workload in place (no full render).
        workload_holder = ft.Container(content=_mk_workload(d))
        workload_ui = workload_holder

        def _refresh_results():
            """In-place refresh of the generated plan after an inline row delete —
            rebinds the payload and swaps table body + KPIs + workload + chips
            without a full app.render() (which costs 0.6–5 s on Flet 0.85)."""
            nonlocal d
            d = plan_payload(app)
            _refresh_table()
            kpi_strip.controls = kpi_pairs(_kpi_tiles_for(d))
            kpi_strip.update()
            workload_holder.content = _mk_workload(d)
            workload_holder.update()
            try:
                _refresh_story_externals()
            except Exception:
                pass
        app._reg_refresh_results = _refresh_results   # let earlier handlers reach it

        if mismatch:
            exports = ft.Container(
                ft.Row([ft.Icon(ft.Icons.LOCK_OUTLINE, size=15, color=T.INK_3),
                        ft.Text(strings.t("reg_resolve_mismatch"),
                                size=12, color=T.INK_3, weight=ft.FontWeight.W_500)],
                       spacing=8),
                padding=10, bgcolor=T.CARD_2, border_radius=T.R)
        else:
            def _exp_btn(label, icon, color, fmt):
                return ft.OutlinedButton(
                    content=ft.Row([ft.Icon(icon, size=17, color=color),
                                    ft.Text(label, size=13.5, weight=ft.FontWeight.W_600,
                                            color=T.INK)], spacing=8, tight=True),
                    on_click=_export(fmt), height=44,
                    style=ft.ButtonStyle(
                        bgcolor={"": T.CARD},
                        side=ft.BorderSide(1, T.BORDER),
                        shape=ft.RoundedRectangleBorder(radius=T.R),
                        padding=ft.Padding.symmetric(horizontal=15, vertical=0)))
            import platform_caps as _pc_exp2
            _exports_row = [
                _exp_btn("Word", ft.Icons.DESCRIPTION, T.BRAND_GRAD_1, "docx"),
                _exp_btn("Excel", ft.Icons.TABLE_CHART, T.GREEN, "xlsx"),
                _exp_btn("PDF", ft.Icons.PICTURE_AS_PDF, T.RED, "pdf"),
            ]
            # JSON excluded on mobile (no phone use case); desktop keeps it.
            if not _pc_exp2.is_mobile():
                _exports_row.append(
                    _exp_btn("JSON", ft.Icons.DATA_OBJECT, T.STORY, "json"))
            exports = ft.Row(_exports_row, spacing=8, wrap=True)

        _s_kind = app._reg_export_msg[0] if app._reg_export_msg else "ok"
        _s_text = app._reg_export_msg[1] if app._reg_export_msg else ""
        _s_ok = (_s_kind == "ok")
        _status_icon = ft.Icon(
            ft.Icons.CHECK_CIRCLE if _s_ok else ft.Icons.ERROR_OUTLINE,
            size=16, color=(T.GREEN if _s_ok else T.RED))
        _status_txt = ft.Text(_s_text, size=12, color=(T.GREEN if _s_ok else T.RED),
                              weight=ft.FontWeight.W_500, selectable=True, expand=True)
        status = ft.Container(
            ft.Row([_status_icon, _status_txt], spacing=8),
            padding=10, bgcolor=(T.GREEN_SOFT if _s_ok else T.RED_SOFT),
            border_radius=T.R, margin=ft.Margin.only(top=10),
            visible=bool(app._reg_export_msg))
        _status_cell[0] = status   # wire mutable ref for in-place updates

        app._reg_send_btn = green_btn(strings.t("reg_send"), icon=ft.Icons.SEND, on_click=_email)
        email_picker = email_recipient_picker(
            app, "_reg_email_to", is_open_key="_reg_email_open", sync_key="reg_emails",
            trailing=app._reg_send_btn)
        email_row = ft.Column([
            ft.Divider(height=20, color=T.BORDER),
            ft.Text(strings.t("reg_email_plan_hdr"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
            ft.Container(height=8),
            email_picker,
            ft.Text(strings.t("reg_email_attaches"), size=11, color=T.INK_3,
                    weight=ft.FontWeight.W_500),
        ], spacing=6)

        # Regenerate: re-run the plan on the current selection without scrolling
        # back up to the Generate button. With the per-suite caches this is
        # near-instant on an unchanged selection.
        regen_btn = ghost_btn(
            strings.t("reg_regenerating") if app._reg_busy else strings.t("reg_regenerate"),
            icon=ft.Icons.REFRESH,
            on_click=(None if app._reg_busy else _regenerate))

        results = card(ft.Column([
            ft.Row([sec_head("4", strings.t("reg_plan")), ft.Container(expand=True), regen_btn],
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(height=12), kpi_strip,
            ft.Container(height=14), table,
            workload_ui, ft.Divider(height=22, color=T.BORDER),
            ft.Text(strings.t("reg_export_hdr"), size=10.5, weight=ft.FontWeight.BOLD, color=T.INK_3),
            ft.Container(height=8), exports, email_row, status,
        ], spacing=0))

    calc_btn = primary_btn(strings.t("reg_generating") if app._reg_busy else strings.t("reg_generate_regression"),
                           icon=ft.Icons.CALCULATE, on_click=_calculate,
                           disabled=app._reg_busy or not app._reg_selected)
    _calc_btn_cell[0] = calc_btn   # store ref so _calculate can mutate it in place
    # (No more key= scroll anchor here. Flet 0.85.3's ScrollableControl.
    # scroll_to() DOES support key-based targeting — the param is just named
    # `scroll_key`, not `key` (confirmed by reading the pinned wheel's source
    # directly); `key=` raised the TypeError seen live. Moot either way for
    # this button: _calculate() no longer needs to anchor scroll restoration
    # here because it no longer triggers a page-shrinking render in the
    # first place. Every scroll_to() call site in this app is deliberately
    # left unawaited/inert — a same-day attempt to make them actually
    # execute (via page.run_task) caused real client-side render corruption
    # on any screen with back-to-back renders and was reverted app-wide;
    # see main.py's _scroll_to_key docstring.)

    _gen_lbl = ft.Text(strings.t("reg_generating_reading", store=backend_setup.case_store_label(app)),
                       size=12.5, color=T.INK_3, weight=ft.FontWeight.W_500,
                       no_wrap=False, expand=True)
    _gen_bar = ft.ProgressBar(value=None, color=T.VIOLET, bgcolor=T.CARD_2,
                              bar_height=6, border_radius=99)
    app._reg_gen_parts = (_gen_lbl, _gen_bar)
    gen_spinner = ft.Container(
        ft.Column([
            ft.Row([ft.ProgressRing(width=18, height=18, stroke_width=2.5, color=T.VIOLET),
                    _gen_lbl],
                   spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(height=8),
            _gen_bar,
        ], spacing=0, tight=True),
        padding=ft.Padding.symmetric(vertical=10, horizontal=12),
        margin=ft.Margin.only(top=10),
        bgcolor=getattr(T, "VIOLET_SOFT", T.CARD_2), border_radius=T.R,
        visible=app._reg_busy)
    _gen_spinner_cell[0] = gen_spinner   # so _calculate can show it in place
    app._reg_gen_spinner = gen_spinner   # current on-screen spinner, for live count
                                         # progress (the _work closure may predate the
                                         # busy re-render, so target the latest one)

    # card2 (Sprint Capacity) + card3 (Effort mode — its "on" body carries
    # formula pills, a dropdown and numeric fields, see the comment above
    # _build_card3_body) were always laid out side-by-side via expand=1/expand=1,
    # which is fine at desktop widths but on a ~390px phone splits into two
    # ~185px columns and squeezes card3's content down to a barely-readable
    # sliver. Stack them vertically on mobile instead — same cards, same
    # content, just one per row so nothing has to shrink below its own
    # minimum content width. Desktop keeps the original side-by-side Row.
    import platform_caps as _pc_cards
    if _pc_cards.is_mobile():
        _cards_row = ft.Column([card2, ft.Container(height=14), card3], spacing=0)
    else:
        _cards_row = ft.Row([ft.Container(card2, expand=1),
                              ft.Container(card3, expand=1)],
                             spacing=14,
                             vertical_alignment=ft.CrossAxisAlignment.START)
    body_children = [card1, ft.Container(height=14),
                     _cards_row,
                     ft.Container(height=16), calc_btn, gen_spinner, calc_note_wrap]
    if results is not None:
        body_children += [ft.Container(height=16), results]
    elif app._reg_busy:
        from main import card as _card, skeleton_rows as _skel
        body_children += [ft.Container(height=16), _card(_skel(6))]

    body = ft.Column(body_children, spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
    return app.shell(strings.t("nav_regression"),
                     strings.t("reg_subtitle"), body,
                     right=ghost_btn(strings.t("reg_use_setup_selection"), icon=ft.Icons.DOWNLOAD,
                                     on_click=_use_setup_selection),
                     badge=strings.t("reg_step_badge"))
# perf: lazy-build dropdown rows to keep full renders cheap
