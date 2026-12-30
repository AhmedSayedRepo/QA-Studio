# Failure analysis foundation (Sprint 1)

QA Studio now associates optional, deterministic diagnostics with failures in
its live Selenium inspection walk and normalized performance results. The
existing runner, thresholds, continuation rules, metrics, retries, selectors,
native artifacts and reporting layout remain authoritative and unchanged.

## Architecture and scope

`failure_analysis/models.py` contains frozen dataclasses and stable string enums,
following `tracker/models.py` and `perf/models.py`. No new execution-result model
competes with `PerfResult` or the existing inspection result dictionary.

```
existing failure processing
  -> integration adapter (existing facts and artifact references)
  -> FailureCollector -> FailureAnalysisContext
  -> AnalyzerRegistry -> FailureAnalyzer.supports / analyze
  -> FailureAnalysis(context, structured results, schema_version=1)
  -> optional field in existing result / report / history
```

The package uses only the standard library and the existing local diagnostic
logger. It makes no network call itself and has no self-healing, selector
modification, retry policy, dynamic discovery, or endpoint. The one AI step
(`ai_triage.py`, off by default, below) gets its `ask` function from the caller.

The registry owns explicit analyzer registration in `failure_analysis/__init__.py`.
To add an analyzer, implement `FailureAnalyzer` from `ports.py` and register an
instance once during application composition. `register()` rejects duplicate
identifiers. Registration order is deterministic; readers take a locked snapshot.
Multiple supported findings can coexist. Unsupported, broken or malformed plugins
cannot suppress valid findings from other plugins. No finding produces `UNKNOWN`.

`TimeoutAnalyzer` is the only analyzer in the default registry. It recognizes exact, qualified
runtime exception identities (Python, Selenium, Playwright, and selected Java
timeout classes), including JMeter's explicit non-HTTP exception-code field.
It does not classify a message merely because it says "timeout", an HTTP 504,
an unresolved locator, or a breached latency threshold. Confidence 1.0 refers to
the observed category, not a root cause; probable cause is left unset.

## Data contract

- `FailureAnalysisContext`: execution/run identifiers, optional case/step identity,
  test name, failed command, typed locator, exception type/message, optional safe
  stack frames, UTC timestamp, page URL, selected runtime attributes, attempt,
  duration in milliseconds, and normalized evidence.
- `FailureEvidence`: stable per-context evidence identifier, type, source,
  timestamp, text value or artifact reference, and typed scalar attributes.
- `AnalysisResult`: category, optional probable cause/confidence, severity,
  explanation, supporting evidence identifiers, recommendations, analyzer ID/version.
- Categories: locator, timeout, assertion, navigation, network, backend,
  authentication, environment, data, unknown.

Absent facts remain absent. Inspection run IDs and case execution IDs are UUIDs.
The inspection attempt is one inspection traversal; existing internal action
fallbacks are not represented as new test attempts. Source step numbers are joined
when a compiled intent spans multiple original steps.

JMeter analysis describes the existing **failure group**, not an invented test
case or virtual-user execution. Contexts retain a caller-provided scenario ID;
otherwise case identity and attempt are absent. Each group references its first
failed CSV row, records the original timestamp/elapsed time when available,
response code, group count, and message provenance. Its execution ID is scoped
to the analysis run and group. The existing top-30 group limit is unchanged.
Malformed/missing CSV timestamps fall back to collection time. Threshold-only
and third-party aggregate failures receive run-level UNKNOWN diagnostics.

## Integration and storage

1. `engine.explore_and_map`: after `_todo` records an unresolved inspection step,
   aggregate diagnostics. Navigation, browser-dialog, popup, cart-wait and terminal
   input/frame/upload/keyboard/hover handlers pass the caught exception when available.
   Attempted locators stay in diagnostics without being restored as verified locators.
   Other unresolved steps use
   UNKNOWN instead of inventing an exception. No further action, screenshot,
   console collection, or DOM harvest is triggered by diagnostics.
2. `engine.write_inspection_screens`: write the optional `failure_analysis` field
   into the existing local `inspection-screens.json`. DOM evidence points into
   `screen_captures`, explicitly identified as the last available prior capture,
   not a newly captured failure state. Existing schema version 4 and execution
   plans stay intact; historical readers ignore the extra optional field.
3. `perf.targets.jmeter.parse_jtl`: preserve native `.jtl`, existing groups and
   all metrics; associate diagnostics using original row metadata.
4. `perf.service.run`: after existing threshold evaluation, cover threshold-only
   or third-party aggregate failures. Target exceptions/cancellation still propagate
   exactly as before; this sprint does not fabricate results for crashed processes.
5. `performance._run_worker`: serialize optional diagnostics into the existing
   capped, per-user `perf_history` dictionaries, persisted by `store.save` in the
   existing local credential vault. No cloud schema or database migration.

`FailureAnalysis.to_dict/from_dict` and `serialize_analyses/read_analyses` provide
JSON interoperability. Missing optional history fields are accepted. Additive
fields are ignored on read; unknown taxonomy values become UNKNOWN. Unsupported
future schema versions and malformed records are isolated, without hiding other
valid records. A serialization error omits the problematic diagnostic record,
never the original inspection report or performance history.

There is no automated-test-result HTTP endpoint in the current app. `run_worker.py`
and the Report screen concern title/step generation, so they were intentionally
left untouched. Generated Selenium/TestNG, Playwright and Cypress suites run
outside QA Studio; their native reporters are not replaced or automatically
ingested in Sprint 1. The shared models/registry are ready for future adapters.
CLI callers receive typed diagnostics through `PerfResult`; no new CLI output
file or sidecar persistence policy is introduced.

## Privacy and error isolation

The existing report query sanitizer is shared through `diagnostic_safety.py` with
the same report behavior. Failure evidence additionally strips URL userinfo,
all query parameters and fragments, masks known typed/login values, credential
assignments, auth headers, cookies, bearer/basic credentials, JWTs and signing
metadata. Metadata accepts scalar values only and is bounded. Stack traces retain
frames, not source lines or local variables. Binary/data-URI content is excluded;
screenshots, DOM, raw logs and request/response content require references.
Diagnostic text is limited to 4 KiB; oversized text is omitted before truncation
could expose a secret prefix. Normalization deduplicates evidence and limits
incoming evidence to 64 items and attributes to 32 per item.

No code fetches credentials, request bodies, cookies or headers for diagnostics.
The referenced **existing native artifacts** are not rewritten or audited by this
sprint. Their access, redaction and retention remain the responsibility of their
existing owners. Arbitrary natural-language text cannot be guaranteed secret-free
by regex; adapters should prefer allowlisted metadata and supply known sensitive
values rather than ingesting raw payloads. Future raw-log ingestion requires its
own reviewed redaction policy.

Collection, analyzer, adapter, serialization and logging exceptions are isolated.
The existing rotating `diag_log` sink receives structured `failure_analysis` events
with sanitized run/execution/analyzer/category identifiers; raw exception messages
are never sent to this logger. No diagnostic step determines test pass/fail.

## Verification and follow-up

Offline suite (includes pytest free-function tests, not just unittest discovery):

```
python -m pytest tests perf/tests -q
python -m tracker.contract
python -m tracker.security
python verify_ops.py
```

`tests/test_failure_analysis.py` covers typed models, normalization, privacy,
registry/contract behavior, exact timeout matching, fallback, plugin faults,
observability and schema compatibility. `tests/test_failure_analysis_integration.py`
runs the real browser-inspection method with a deterministic WebDriver boundary,
real CSV parsing, service threshold logic, inspection JSON and existing history
persistence. External browsers/load generators/UI rendering are not required.

Android staging and the manual source-sync package allowlist include the new
package. No APK/executable release or installed-app sync is performed by this
change. Pending release notes exist in all seven languages; VERSION is unchanged.

Deferred: generated-suite result ingestion; per-sample/per-case identity mapping
for load tests; rich failure presentation; legacy artifact privacy/retention audit;
independently reviewed analyzers for additional failure categories. Inspect existing
second-resolution artifact/history IDs, lossy aggregation, and process-exit handling
before extending persistence. None of these adjacent mechanisms is refactored here.

## Generated test runs (rules, no AI)

`failure_analysis/generated_tests.py` diagnoses the failed tests of a generated
Playwright, Cypress or Selenium project. It reads the run's `qa-studio-run.json`
through `run_results.py`; `engine.run_project_tests` returns the analyses as
`failures` and writes a line per failed test to the activity log.

- It has its own registry (site_down, network, browser, credentials, code_error,
  locator, assertion, timeout). The inspection and JMeter paths above keep the
  default registry and are unchanged.
- `AnalysisResult` gained `verdict` (app_bug, test_problem, environment, unknown)
  and `verdict_confidence`. `confidence` is still about the category only. Both
  are additive: older records load as `unknown`.
- `conclude()` gives one answer per test. It is *settled* from 0.8 up; two settled
  verdicts that disagree become `unknown`.
- A missing element is never blamed on the test, and a failed check is only a
  likely app bug (0.6): both need a person or the later AI step.
- Rules match wording that frameworks or our templates write, on the first line
  or in a fixed framework block, so text quoted from the page can't pick the
  verdict. When a template's error text changes, update its rule and test.

### The failure corpus

`tests/failure_corpus/` holds 50 real Playwright failures, each caused on purpose
in a small demo shop: 20 app bugs, 18 test problems, 12 environment problems.
`labels.json` has the true cause and `STORY.md` says what a healthy shop does.
Rebuild with `python tests/failure_corpus/build.py`. Rules alone: 32 right (12
settled), 11 "needs a look", 7 wrong but none of those settled. It covers
Playwright only, and staged failures are simpler than real ones.

Several opposite causes (Pay is gone / Pay was renamed) end in exactly the same
error, so the error text alone can't separate them.

### The AI step (off by default)

With the switch under "After generating: run the tests" on, `ai_triage.py` asks
the app's AI provider about failures the rules did not settle: at most 20
questions per run, identical failures once, tagged `failure_triage` in AI usage.

- Sent: test name, step names, error, and the page outline (`page` in the results
  file: title, headings, buttons, messages, dialogs, frames). Never screenshots.
  `facts_of()` takes out typed values and what the error quotes from the page;
  known secrets, emails and long numbers are masked. A new kind of step label is
  hidden until it is added there.
- Believed only if it quotes the facts. It is never settled, and it can't turn a
  rule's likely app bug into anything but "needs a look": page text can steer it.
- On the corpus, answered blind by a Claude model (not through the app's
  provider): 40 right, 6 "needs a look", 4 wrong, against 32 / 11 / 7 for rules
  alone. No app bug was called anything else. One run on staged failures.

### Reviewing failures and filing a bug

"Review failed tests" under Activity (`failures_ui.py`) lists the failures of the
last run (`failed_tests.py`) with their verdict. The user can set their own; it is
kept on the PC (`verdict_corrections.json`) and shows how often the analysis was
right. It changes no rule by itself.

`bug_report.py` writes the draft with rules only, no AI. Filing goes to the
tracker the stories come from (`create_bug`: Azure DevOps and Jira; elsewhere the
draft can only be copied) and happens only on a press:

- A search for similar open bugs comes first. If it finds some, or fails, the
  user has to press again.
- The bug is linked to its story and gets the screenshot (pictures up to 10 MB).
  If either fails, the bug stays and the dialog says what is missing.
- Creating is never repeated after a timeout, because the bug may exist already.
