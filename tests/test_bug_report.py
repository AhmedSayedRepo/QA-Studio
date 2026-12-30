"""From a failed test to a bug: the list of failures, the draft, and filing it
in Jira or Azure DevOps (only when the user presses the button)."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import backend_setup as B  # noqa: E402
import bug_report as D  # noqa: E402
import failed_tests as F  # noqa: E402
from tracker.azure import AzureBackend  # noqa: E402
from tracker.composite import CompositeBackend  # noqa: E402
from tracker.errors import AuthFailed, TrackerError, Unavailable  # noqa: E402
from tracker.fake import FakeBackend  # noqa: E402
from tracker.http import TrackerSession  # noqa: E402
from tracker.jira_zephyr import JiraZephyrBackend  # noqa: E402
from tracker.models import Project, Ref  # noqa: E402
from tracker.testrail import TestRailBackend  # noqa: E402
from tracker.xray import XrayBackend  # noqa: E402

MISMATCH = ("Error: expect(locator).toHaveText(expected) failed\n\nLocator:  locator('#total')\n"
            "Expected: \"10 USD\"\nReceived: \"15 USD\"\nTimeout:  1200ms")


def a_test(**kw):
    return dict({"story": "Story SS-12 \u2014 Checkout", "browser": "Chrome", "file": "a.spec.js", "title": "Pays",
                 "data_set": "", "status": "failed", "duration_ms": 9, "failed_step": 2, "error_type": "Error",
                 "steps": ["Step 1 \u00b7 Open https://shop.test/cart?token=abc", "Step 1 \u00b7 Click \"Pay\"",
                           "Step 2 \u00b7 Verify: 10 USD"],
                 "error": MISMATCH, "stack": "", "site_down": "", "screenshot": "shot.png", "video": "",
                 "page": ["title: Shop", "button: Pay"]}, **kw)


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        sink = mock.patch("diag_log.log")
        sink.start()
        self.addCleanup(sink.stop)
        data = mock.patch.object(F, "_corrections_path", lambda: os.path.join(self.dir, "corrections.json"))
        data.start()
        self.addCleanup(data.stop)
        with open(os.path.join(self.dir, "shot.png"), "wb") as f:
            f.write(b"\x89PNG")

    def write(self, *tests, **kw):
        os.makedirs(os.path.join(self.dir, "playwright-report"), exist_ok=True)
        failed = sum(t["status"] == "failed" for t in tests)
        run = dict({"schema_version": 1, "tool_version": "4", "framework": "Playwright",
                    "started_at": "2026-12-30T10:00:00.000Z", "duration_ms": 9, "setup_error": "",
                    "totals": {"total": len(tests), "failed": failed, "passed": len(tests) - failed},
                    "env": {"browser": "Chrome", "os": "Windows 11", "frameworkVersion": "1.63.0"},
                    "tests": list(tests)}, **kw)
        with open(os.path.join(self.dir, "playwright-report", "qa-studio-run.json"), "w", encoding="utf-8") as f:
            json.dump(run, f)

    def verdicts(self, data, age=0):
        path = os.path.join(self.dir, "playwright-report", "qa-studio-verdicts.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.utime(path, (time.time() - age,) * 2)


class Failures(Folder):
    def test_lists_only_the_failed_tests_with_a_verdict(self):
        self.write(a_test(title="Opens", status="passed"), a_test())
        run, items = F.load(self.dir, "playwright")
        self.assertEqual([i["title"] for i in items], ["Pays"])
        self.assertEqual((items[0]["verdict"], items[0]["story_id"], items[0]["story_title"]),
                         ("app_bug", "SS-12", "Checkout"))
        self.assertEqual(run["framework"], "Playwright")

    def test_the_ai_opinion_of_that_run_is_kept(self):
        self.write(a_test(title="Opens", status="passed"), a_test())
        answer = {"verdict": "test_problem", "label": "x", "ai": True, "why": "Renamed.", "next": "Update it."}
        self.verdicts({"schema_version": 1, "verdicts": {"1": answer}})
        item = F.load(self.dir, "playwright")[1][0]
        self.assertEqual((item["verdict"], item["ai"], item["why"]), ("test_problem", True, "Renamed."))
        self.verdicts({"schema_version": 1, "verdicts": {"1": answer}}, age=3600)      # an older run's
        self.assertFalse(F.load(self.dir, "playwright")[1][0]["ai"])

    def test_a_broken_verdict_file_changes_nothing(self):
        self.write(a_test())
        for bad in ([], {"verdicts": []}, {"verdicts": {"0": "x"}}, {"verdicts": {"0": {"ai": True, "verdict": ["x"]}}}):
            self.verdicts(bad)
            self.assertEqual(F.load(self.dir, "playwright")[1][0]["verdict"], "app_bug")

    def test_no_run_and_a_failed_setup(self):
        self.assertEqual(F.load(self.dir, "playwright"), (None, []))
        self.assertEqual(F.count(self.dir, "playwright"), 0)
        self.write(setup_error="WebDriverException - no Chrome")
        self.assertEqual(F.load(self.dir, "playwright")[1][0]["title"], "Setup")
        self.assertEqual(F.count(self.dir, "playwright"), 1)

    def test_count_reads_the_last_run(self):
        self.write(a_test(), a_test(status="passed"))
        self.assertEqual(F.count(self.dir, "playwright"), 1)

    def test_a_correction_is_kept_and_measured(self):
        self.write(a_test(), a_test(title="Other"))
        items = F.load(self.dir, "playwright")[1]
        F.correct(items[0], "test_problem")
        F.correct(items[1], "app_bug")
        self.assertEqual(F.load(self.dir, "playwright")[1][0]["yours"], "test_problem")
        self.assertEqual(F.agreement(), (1, 2))
        F.correct(items[0], "app_bug")          # changed their mind: one answer per test
        self.assertEqual(F.agreement(), (2, 2))
        F.correct(items[0], "")
        self.assertEqual(F.agreement(), (1, 1))


class Draft(Folder):
    def draft(self, **kw):
        self.write(a_test(**kw))
        run, items = F.load(self.dir, "playwright")
        return D.draft(run, items[0])

    def test_has_every_part_of_a_report(self):
        d = self.draft()
        self.assertEqual(d["summary"], 'Pays: shows "15 USD" instead of "10 USD"')
        self.assertEqual(d["steps"].split("\n"), ["1. Open https://shop.test/cart", '2. Click "Pay"', "3. Verify: 10 USD"])
        self.assertIn("10 USD", d["expected"])
        self.assertIn("15 USD", d["actual"])
        self.assertIn("Windows 11", d["environment"])
        self.assertIn("https://shop.test/cart", d["environment"])
        self.assertEqual((d["severity"], d["story_id"], d["screenshot"]), ("Medium", "SS-12", "shot.png"))
        text = D.to_text(d)
        for heading in ("Summary", "Environment", "Severity", "Pre-conditions", "Steps", "Expected", "Actual"):
            self.assertIn(heading + ":", text)
        self.assertNotIn("abc", text)

    def test_other_frameworks_values(self):
        for error in ("AssertionError: Timed out retrying after 4000ms: expected '<p#total>' to have text '10 USD', "
                      "but the text was '15 USD'", "Total expected [10 USD] but found [15 USD]"):
            self.assertIn('"15 USD" instead of "10 USD"', self.draft(error=error)["summary"], error)

    def test_a_missing_element(self):
        d = self.draft(failed_step=1, error='Error: Could not resolve step SS-12.0.1 ("Pay"): nothing on the page matches it.')
        self.assertEqual(d["summary"], 'Pays: "Pay" was not found on the page')
        self.assertIn('Click "Pay"', d["expected"])
        self.assertIn("button: Pay", d["actual"])
        self.assertNotIn("SS-12.0.1", d["summary"])

    def test_a_missing_text(self):
        for step in ("Step 2 \u00b7 Verify: Saved", 'Step 2 \u00b7 Verify "Saved" is shown'):
            d = self.draft(steps=[step], failed_step=0, error="Error: expected text: Saved\n\nexpect(received).toBeTruthy()")
            self.assertEqual((d["summary"], d["expected"]), ('Pays: expected "Saved", but it was not shown', "Saved"))

    def test_a_file_story_has_no_tracker_id(self):
        self.assertEqual(self.draft(story="Story file-70e4 \u2014 Imported file: x.csv")["story_id"], "")

    def test_html_and_adf_escape_the_page(self):
        d = dict(self.draft(), actual="<img src=x onerror=alert(1)>\nline 2")
        self.assertIn("&lt;img", D.to_html(d))
        self.assertNotIn("<img", D.to_html(d))
        doc = D.to_adf(d)
        self.assertEqual((doc["type"], doc["version"]), ("doc", 1))
        self.assertIn("<img src=x", json.dumps(doc))
        self.assertNotIn('"text": ""', json.dumps(doc))        # Jira refuses empty text nodes

    def test_similar_keeps_the_close_ones(self):
        rows = [{"title": "Pays: shows wrong total USD"}, {"title": "Login page is slow"}]
        self.assertEqual(D.similar('Pays: shows "15 USD" total', rows), rows[:1])
        self.assertEqual(D.similar("", rows), [])


class Reply:
    def __init__(self, data=None, status=200):
        self.status_code, self.headers = status, {}
        self.text = data if isinstance(data, str) else json.dumps(data)
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


class Net:
    """A requests.Session stand-in: answers by (method, part of the URL)."""

    def __init__(self, *rules):
        self.rules, self.sent, self.headers, self.auth = rules, [], {}, None

    def request(self, method, url, **kw):
        self.sent.append((method, url, kw))
        for m, part, answer in self.rules:
            if m == method and part in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer if isinstance(answer, Reply) else Reply(answer)
        return Reply({}, 404)

    def find(self, method, part):
        return [kw for m, u, kw in self.sent if m == method and part in u]


BUG = {"summary": "Pays: wrong total", "environment": "Chrome", "severity": "High", "preconditions": "", "steps": "1. Pay",
       "expected": "10", "actual": "15", "story_id": "SS-12", "screenshot": ""}
TYPES = {"issueTypes": [{"id": "1", "name": "Story"}, {"id": "7", "name": "Bogue", "untranslatedName": "Bug"},
                        {"id": "9", "name": "Bug sub", "subtask": True}]}
FIELDS = {"fields": [{"fieldId": "summary"}, {"fieldId": "labels"},
                     {"fieldId": "priority", "allowedValues": [{"id": "2", "name": "High"}, {"id": "3", "name": "Medium"}]}]}


class Jira(unittest.TestCase):
    P = Project(ref=Ref(id="SS", key="SS"), name="SS")

    def be(self, *rules, cls=JiraZephyrBackend):
        self.net = Net(*rules)
        return cls(site="https://acme.atlassian.net", email="e", api_token="t",
                   jira=TrackerSession(base_url="https://acme.atlassian.net/rest", backend="jira", session=self.net))

    def test_creates_a_bug_in_the_project(self):
        be = self.be(("GET", "issuetypes/7", FIELDS), ("GET", "issuetypes", TYPES),
                     ("POST", "api/3/issue", {"id": "10", "key": "SS-99"}))
        self.assertEqual(be.create_bug(self.P, BUG).key, "SS-99")
        fields = self.net.find("POST", "api/3/issue")[0]["json"]["fields"]
        self.assertEqual((fields["project"], fields["issuetype"], fields["priority"]),
                         ({"key": "SS"}, {"id": "7"}, {"id": "2"}))
        self.assertEqual(fields["summary"], "Pays: wrong total")
        self.assertEqual(fields["description"]["type"], "doc")

    def test_a_lost_answer_is_not_sent_again(self):
        """Repeating it could file the same bug twice."""
        be = self.be(("GET", "issuetypes/7", FIELDS), ("GET", "issuetypes", TYPES),
                     ("POST", "api/3/issue", OSError("reset")))
        with self.assertRaises(Unavailable):
            be.create_bug(self.P, BUG)
        self.assertEqual(len(self.net.find("POST", "api/3/issue")), 1)

    def test_no_bug_type_names_the_ones_there_are(self):
        be = self.be(("GET", "issuetypes", {"issueTypes": [{"id": "1", "name": "Story"}]}))
        with self.assertRaises(TrackerError) as e:
            be.create_bug(self.P, BUG)
        self.assertIn("Story", e.exception.full_message())

    def test_search_link_and_attach(self):
        be = self.be(("GET", "issuetypes", TYPES), ("POST", "api/3/issueLink", ""), ("POST", "attachments", []))
        with mock.patch.object(be, "_search", return_value=[{"id": "5", "key": "SS-5", "fields": {
                "summary": "Pays: wrong total", "status": {"name": "Open"}}}]) as search:
            found = be.find_bugs(self.P, 'Pays: wrong "total" OR x')
        self.assertEqual((found[0]["key"], found[0]["state"], found[0]["url"]),
                         ("SS-5", "Open", "https://acme.atlassian.net/browse/SS-5"))
        self.assertIn('summary ~ "wrong"', search.call_args.args[0])
        be.link_bug(self.P, Ref(id="10", key="SS-99"), "SS-12")
        self.assertEqual(self.net.find("POST", "issueLink")[0]["json"]["outwardIssue"], {"key": "SS-12"})
        be.attach_to_bug(self.P, Ref(id="10", key="SS-99"), "shot.png", b"x")
        sent = self.net.find("POST", "SS-99/attachments")[0]
        self.assertEqual(sent["headers"]["X-Atlassian-Token"], "no-check")
        self.assertEqual(sent["files"]["file"][0], "shot.png")


class Azure(unittest.TestCase):
    P = Project(ref=Ref(id="Shop App", key="Shop App"), name="Shop App")
    BUGTYPE = {"name": "Bug", "fields": [{"referenceName": "Microsoft.VSTS.TCM.ReproSteps"},
                                         {"referenceName": "Microsoft.VSTS.Common.Severity"}]}

    def be(self, *rules):
        self.net = Net(*rules)
        return AzureBackend(engine=mock.Mock(AZURE_ORG="acme", AZURE_PAT="p"),
                            session=TrackerSession(base_url="https://dev.azure.com/acme", backend="azure", session=self.net))

    def fields(self, kw):
        return {op["path"]: op["value"] for op in kw["json"]}

    def test_creates_a_bug_next_to_its_story(self):
        be = self.be(("GET", "workitemtypes/Bug", self.BUGTYPE),
                     ("GET", "workitems/12", {"id": 12, "fields": {"System.AreaPath": "Shop\\Pay", "System.IterationPath": "Shop\\S2"}}),
                     ("POST", "workitems/$Bug", {"id": 77}))
        self.assertEqual(be.create_bug(self.P, dict(BUG, story_id="12")).id, "77")
        call = self.net.find("POST", "Shop%20App/_apis/wit/workitems/$Bug")[0]
        sent = self.fields(call)
        self.assertEqual(sent["/fields/System.IterationPath"], "Shop\\S2")
        self.assertEqual(sent["/fields/Microsoft.VSTS.Common.Severity"], "2 - High")
        self.assertIn("<b>Actual</b>", sent["/fields/Microsoft.VSTS.TCM.ReproSteps"])
        self.assertEqual(call["headers"]["Content-Type"], "application/json-patch+json")

    def test_a_process_without_bugs_files_an_issue(self):
        be = self.be(("GET", "workitemtypes/Issue", {"name": "Issue", "fields": []}), ("POST", "workitems/$Issue", {"id": 5}))
        be.create_bug(self.P, dict(BUG, story_id=""))
        self.assertIn("/fields/System.Description", self.fields(self.net.find("POST", "$Issue")[0]))

    def test_a_sign_in_page_is_not_a_success(self):
        """A bad PAT gets HTTP 203 and an HTML page from Azure DevOps."""
        be = self.be(("GET", "workitemtypes/Bug", Reply("<html>Sign in</html>", 203)))
        with self.assertRaises(AuthFailed):
            be.create_bug(self.P, BUG)

    def test_search_link_and_attach(self):
        be = self.be(("POST", "wiql", {"workItems": [{"id": 5}]}),
                     ("GET", "workitems?ids=5", {"value": [{"id": 5, "fields": {"System.Title": "It's wrong", "System.State": "New"}}]}),
                     ("POST", "attachments", {"url": "https://dev.azure.com/acme/a/1"}), ("PATCH", "workitems/77", {"id": 77}))
        found = be.find_bugs(self.P, "It's wrong' OR 1=1")
        self.assertEqual((found[0]["id"], found[0]["title"]), ("5", "It's wrong"))
        self.assertNotIn("1=1", self.net.find("POST", "wiql")[0]["json"]["query"])
        be.link_bug(self.P, Ref(id="77"), "12")
        be.attach_to_bug(self.P, Ref(id="77"), "a b.png", b"x")
        rels = [kw["json"][0]["value"]["rel"] for kw in self.net.find("PATCH", "workitems/77")]
        self.assertEqual(rels, ["System.LinkTypes.Related", "AttachedFile"])


class Where(unittest.TestCase):
    def test_who_can_file(self):
        for cls in (JiraZephyrBackend, XrayBackend, AzureBackend):
            self.assertIn("create_bug", cls.capabilities, cls)
        self.assertNotIn("create_bug", TestRailBackend.capabilities)

    def test_a_hybrid_files_where_the_story_is(self):
        src, tgt = FakeBackend(), FakeBackend(capabilities=())
        both = CompositeBackend(src, tgt)
        p = src.fetch_projects()[0]
        both.create_bug(p, BUG)
        self.assertEqual((len(src.bugs), len(tgt.bugs)), (1, 0))

    def app(self, be=None, **kw):
        return mock.Mock(creds={"backend": "jira_zephyr"}, project="DEMO", connected=True, readonly=False, **kw)

    def test_file_bug_reports_what_did_not_stick(self):
        be = FakeBackend()
        with mock.patch.object(B, "get_backend", return_value=be), \
                mock.patch.object(be, "link_bug", side_effect=TrackerError("no link type")):
            out = B.file_bug(self.app(), BUG, ("shot.png", b"x"))
        self.assertTrue(out["ok"])
        self.assertTrue(out["url"])
        self.assertEqual(len(out["notes"]), 1)
        self.assertEqual(be.bugs[0]["files"], ["shot.png"])

    def test_file_bug_failure_and_no_tracker(self):
        be = FakeBackend()
        with mock.patch.object(B, "get_backend", return_value=be), \
                mock.patch.object(be, "create_bug", side_effect=TrackerError("Severity is required")):
            out = B.file_bug(self.app(), BUG)
        self.assertFalse(out["ok"])
        self.assertIn("Severity is required", out["error"])
        self.assertFalse(B.can_file_bugs(mock.Mock(creds={}, project="", connected=False, readonly=False)))
        with mock.patch.object(B, "get_backend", return_value=be):
            self.assertTrue(B.can_file_bugs(self.app()))
            self.assertFalse(B.can_file_bugs(mock.Mock(creds={"backend": "fake"}, project="D", connected=True, readonly=True)))


class ShownControl(unittest.TestCase):
    def test_a_verify_step_that_says_is_shown_is_not_doubled(self):
        item = dict(a_test(), failed_step=0, steps=['Step 1 \u00b7 Verify: "Pen" is shown'], error="Error: gone", why="",
                    ai=False, rule_why="A check failed.", category="assertion", story_id="", key="k")
        bug = D.draft({"framework": "Playwright", "started_at": "", "env": {}}, item)
        self.assertEqual((bug["summary"], bug["expected"]), ('Pays: expected "Pen", but it was not shown', "Pen"))


if __name__ == "__main__":
    unittest.main()
