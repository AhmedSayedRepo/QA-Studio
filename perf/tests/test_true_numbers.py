"""The numbers and the verdict must describe what the site really did.

Run:  python -m unittest perf.tests.test_true_numbers -v
"""
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

from perf import reasons, report, service
from perf.har import scenarios_from_har
from perf.models import (Assertion, AssertionKind, FailureGroup, LoadProfile, PerfRequest,
                         PerfResult, PerfScenario)
from perf.targets.jmeter import JMeterTarget, parse_jtl

HEAD = ("timeStamp,elapsed,label,responseCode,responseMessage,threadName,dataType,success,failureMessage,"
        "bytes,sentBytes,grpThreads,allThreads,URL,Latency,IdleTime,Connect\n")
SITE = "https://shop.test"


def _parse(*rows):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "r.jtl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(HEAD + "".join(rows))
        return parse_jtl(path)


def _row(ts, ms, label, code=200, ok="true", thread="Load 1-1", url="https://shop.test/x", msg="OK", users=1):
    return f"{ts},{ms},{label},{code},{msg},{thread},text,{ok},,1,1,{users},{users},{url},1,0,1\n"


def _har(*entries):
    """entries = (method, path, status, sent cookies, set-cookie)"""
    out = [{"startedDateTime": "2026-08-04T10:00:0%d.000Z" % i,
            "request": {"method": m, "url": SITE + p,
                        "headers": ([{"name": "Cookie", "value": sent}] if sent else [])
                        + [{"name": "If-None-Match", "value": "x"}]},
            "response": {"status": st, "content": {"mimeType": "text/html"},
                         "headers": [{"name": "Set-Cookie", "value": c}] if c else []}}
           for i, (m, p, st, sent, c) in enumerate(entries)]
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.har")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"log": {"entries": out}}, f)
        return scenarios_from_har(path)


def _plan(scenarios, profile=None):
    with tempfile.TemporaryDirectory() as d:
        return ET.parse(JMeterTarget().emit(scenarios, profile or LoadProfile(), d).entry).getroot()


def _prop(node, name):
    return next((e.text or "" for e in node.iter() if e.get("name") == name), None)


class Counting(unittest.TestCase):
    def test_the_journey_total_is_not_a_request(self):
        r = _parse(_row(1000, 100, "GET /a"), _row(1100, 100, "GET /b"),
                   _row(1000, 9000, "Checkout", code="", url="null",
                        msg='"Number of samples in transaction : 2, number of failing samples : 0"'))
        self.assertEqual((r.samples, r.errors, r.p95_ms), (2, 0, 100))
        self.assertEqual([q.label for q in r.per_request], ["GET /a", "GET /b"])

    def test_the_hops_of_a_followed_redirect_belong_to_their_request(self):
        r = _parse(_row(1000, 200, "POST /login"), _row(1000, 90, "POST /login-0", code=302),
                   _row(1090, 110, "POST /login-1"), _row(1300, 50, "GET /a"))
        self.assertEqual(r.samples, 2)

    def test_a_real_address_that_ends_in_a_number_still_counts(self):
        r = _parse(_row(1000, 100, "GET /order"), _row(1100, 100, "GET /order-1"),
                   _row(1010, 20, "GET /order-2", thread="Load 1-2"))
        self.assertEqual(r.samples, 3)

    def test_requests_per_second_runs_to_the_last_answer(self):
        r = _parse(_row(1000, 100, "GET /a"), _row(2000, 1000, "GET /a"))
        self.assertEqual((r.duration_s, r.throughput_rps), (2.0, 1.0))

    def test_the_timeline_adds_up(self):
        rows = [_row(1000 + 100 * i, 50, "GET /a", ok="false" if i == 5 else "true", users=min(10, i))
                for i in range(900)]
        r = _parse(*rows)
        self.assertLessEqual(len(r.timeline), 41)
        self.assertEqual(sum(p.samples for p in r.timeline), 900)
        self.assertEqual(sum(p.errors for p in r.timeline), 1)
        self.assertAlmostEqual(sum(p.width_s for p in r.timeline), r.duration_s, places=3)
        self.assertAlmostEqual(r.timeline[3].rps, 10, delta=1)
        self.assertEqual(r.timeline[-1].users, 10)


class Plan(unittest.TestCase):
    def test_a_recorded_redirect_is_checked_not_followed(self):
        plan = _plan(_har(("POST", "/login", 302, "", ""), ("GET", "/home", 200, "", "")))
        follow = [_prop(s, "HTTPSampler.follow_redirects") for s in plan.iter("HTTPSamplerProxy")]
        self.assertEqual(follow, ["false", "true"])

    def test_a_cached_answer_is_asked_for_in_full(self):
        req = _har(("GET", "/a", 304, "", ""))[0].requests[0]
        self.assertEqual(req.assertions[0].value, "200")
        self.assertNotIn("If-None-Match", req.headers)

    def test_a_404_in_the_recording_is_the_expected_answer(self):
        plan = _plan([PerfScenario("a", "A", [PerfRequest(url=SITE + u, assertions=[
            Assertion(AssertionKind.STATUS, code)]) for u, code in (("/a", "404"), ("/b", "200"), ("/c", "500"))])])
        self.assertEqual([_prop(a, "Assertion.assume_success") for a in plan.iter("ResponseAssertion")],
                         ["true", "false", "false"])

    def test_the_full_load_lasts_the_whole_duration(self):
        plan = _plan([PerfScenario("a", "A", [PerfRequest(url=SITE)])],
                     LoadProfile(users=5, ramp_up_s=30, duration_s=60))
        self.assertEqual(_prop(plan, "ThreadGroup.duration"), "90")
        self.assertEqual(_prop(plan, "LoopController.loops"), "-1")

    def test_each_user_gets_a_session_of_its_own(self):
        scs = _har(("GET", "/start", 200, "seen=1; sid=OLD", ""), ("POST", "/login", 302, "seen=1; sid=OLD", "sid=REC; Path=/"),
                   ("GET", "/home", 200, "seen=1; sid=REC", ""))
        plan = _plan(scs)
        jar = plan.find(".//CookieManager")
        self.assertEqual(_prop(jar, "CookieManager.clearEachIteration"), "true")
        cookies = {e.get("testname"): _prop(e, "Cookie.value") for e in jar.iter("elementProp")}
        self.assertEqual(cookies, {"seen": "1", "sid": "OLD"})
        self.assertNotIn("REC", ET.tostring(plan, encoding="unicode"))
        self.assertNotIn("Cookie", [e.text for e in plan.iter("stringProp") if e.get("name") == "Header.name"])
        self.assertEqual(service.shared_login(scs), [])

    def test_a_sign_in_from_before_the_recording_is_reported(self):
        self.assertEqual(service.shared_login(_har(("GET", "/home", 200, "PHPSESSID=abc; _ga=1", ""))), ["Cookie"])
        self.assertEqual(service.shared_login(_har(("GET", "/home", 200, "_ga=1; csrftoken=2", ""))), [])
        own = [PerfScenario("a", "A", [PerfRequest(url=SITE, headers={"Authorization": "Bearer {{token}}"})])]
        self.assertEqual(service.shared_login(own), [])
        self.assertEqual(service.shared_login(service.with_auth(own, "Bearer abc")), ["Authorization"])

    def test_a_cookie_with_a_variable_stays_with_its_request(self):
        plan = _plan([PerfScenario("a", "A", [PerfRequest(url=SITE, headers={"Cookie": "a=1; t={{token}}"})])])
        self.assertIn("t=${token}", [e.text for e in plan.iter("stringProp") if e.get("name") == "Header.value"])

    def test_recorded_cookies_cannot_run_code(self):
        plan = _plan([PerfScenario("a", "A", [PerfRequest(url=SITE, headers={"Cookie": 'a"b=1; x=${__groovy(1)}'})])])
        text = ET.tostring(plan, encoding="unicode")
        self.assertNotIn("${__groovy", text.replace("\\${__groovy", ""))


class Trial(unittest.TestCase):
    def test_one_user_one_round_no_long_pauses(self):
        class Target(JMeterTarget):
            def run(self, project, on_event=None, **kw):
                self.plan, self.report = ET.parse(project.entry).getroot(), project.report_dir
                return PerfResult("a", "jmeter", samples=1, errors=self.errors)
        scs = [PerfScenario("a", "A", [PerfRequest(url=SITE, think_ms=30000)])]
        for errors, works in ((0, True), (1, False)):
            target = Target()
            target.errors = errors
            with tempfile.TemporaryDirectory() as d:
                self.assertIs(service.trial(scs, d, target).threshold_pass, works)
            self.assertEqual([_prop(target.plan, n) for n in (
                "ThreadGroup.num_threads", "LoopController.loops", "ThreadGroup.scheduler", "ConstantTimer.delay")],
                ["1", "1", "false", "500"])
            self.assertEqual(target.report, "")


class Verdict(unittest.TestCase):
    ALL = {"p95_ms": 800, "p99_ms": 1000, "error_rate": 0.01, "min_throughput_rps": 50}
    GOOD = dict(samples=100, p95_ms=100, p99_ms=200, throughput_rps=60)

    def test_badge_and_sentence_agree_for_every_budget(self):
        for bad, words in ((dict(p95_ms=900), "95% of requests"), (dict(p99_ms=5000), "99% of requests"),
                           (dict(errors=9), "requests failed"), (dict(throughput_rps=1), "requests per second")):
            profile = LoadProfile(thresholds=self.ALL)
            res = service.apply_thresholds(PerfResult("a", "jmeter", **{**self.GOOD, **bad}), profile)
            html = report.render_html(res, profile)
            self.assertIs(res.threshold_pass, False)
            self.assertIn("FAILED because", html)
            self.assertIn(words, html)
            self.assertNotIn("PASSED", html)
        res = service.apply_thresholds(PerfResult("a", "jmeter", **self.GOOD), profile)
        self.assertIn("PASSED", report.render_html(res, profile))

    def test_every_budget_is_listed(self):
        html = report.render_html(PerfResult("a", "jmeter"), LoadProfile(thresholds=self.ALL))
        for words in ("p95 &le; 800 ms", "p99 &le; 1000 ms", "errors &le; 1.0%", "at least 50 requests/s"):
            self.assertIn(words, html)


class Reasons(unittest.TestCase):
    MISMATCH = "Test failed: code expected to equal /\n\n****** received  : [[[5]]]00\n\n****** comparison: [[[2]]]00\n\n/"

    def test_reasons_are_plain_words(self):
        for code, message, key in (
                ("500", self.MISMATCH, "server"), ("503", "x", "busy"), ("401", self.MISMATCH, "auth"),
                ("404", self.MISMATCH, "missing"), ("429", "", "limit"),
                ("201", self.MISMATCH, "status"), ("302", self.MISMATCH, "redirect"),
                ("Non HTTP response code: java.net.UnknownHostException", "", "host"),
                ("Non HTTP response code: org.apache.http.conn.HttpHostConnectException", "Connection refused", "connect"),
                ("Non HTTP response code: java.net.SocketTimeoutException", "Read timed out", "timeout"),
                ("Non HTTP response code: javax.net.ssl.SSLHandshakeException", "", "tls"),
                ("200", "Test failed: text expected to contain /Welcome/", "content"),
                ("", "", "other")):
            group = FailureGroup("GET /a", code, message, 1)
            self.assertEqual(reasons.reason(group)[0], key, (code, message))
            self.assertNotIn("***", reasons.explain(group))
        self.assertIn("got 200", reasons.explain(FailureGroup("a", "201", self.MISMATCH)))


if __name__ == "__main__":
    unittest.main()
