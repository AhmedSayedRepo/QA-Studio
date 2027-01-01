"""The Performance page's one Run button: read the page, try the journey with one
user, ask before a big load, then the load. JMeter itself is replaced here."""
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import flet as ft
    import engine
    import performance as P
    import strings
    from perf.models import FailureGroup, LoadProfile, PerfResult, RequestStat, TimePoint
except ModuleNotFoundError as ex:                      # pragma: no cover
    raise unittest.SkipTest(str(ex))


def _result(ok=True, **k):
    base = dict(scenario_id="s", target="jmeter", samples=100, errors=0, p50_ms=50, p95_ms=100, p99_ms=120,
                throughput_rps=10, duration_s=10, threshold_pass=ok)
    base.update(k)
    return PerfResult(**base)


def _walk(c, out=None, depth=0):
    out = [] if out is None else out
    if c is None or isinstance(c, str) or depth > 40:
        return out
    out.append(c)
    for a in ("content", "controls", "title", "subtitle", "actions"):
        v = getattr(c, a, None)
        for x in (v if isinstance(v, list) else [v]):
            _walk(x, out, depth + 1)
    return out


def _texts(c):
    return [n.value for n in _walk(c) if isinstance(n, ft.Text) and n.value]


class App:
    active = "performance"

    def __init__(self, folder, **values):
        har = os.path.join(folder, "j.har")
        with open(har, "w", encoding="utf-8") as fh:
            json.dump({"log": {"entries": [{
                "request": {"method": "GET", "url": "https://shop.test/a", "headers": []},
                "response": {"status": 200}}]}}, fh)
        self.creds, self.dialogs, self._perf_log = {}, [], []
        self._perf_har_path, self._perf_out_dir = har, os.path.join(folder, "out")
        self._perf_users, self._perf_ramp, self._perf_duration = "5", "2", "10"
        self._perf_running, self._perf_cancel_event = True, threading.Event()
        for k, v in values.items():
            setattr(self, k, v)

    def ui_safe(self, fn):
        fn()

    def _show_dialog(self, dlg):
        self.dialogs.append(dlg)

    def _close_dialog(self):
        pass


class OneRunButton(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.trial = mock.Mock(return_value=_result())
        self.run_ = mock.Mock(return_value=_result())
        self.jmeter = mock.Mock(return_value="/jm/jmeter")
        for p in (mock.patch.object(P.service, "trial", self.trial),
                  mock.patch.object(P.service, "run", self.run_),
                  mock.patch.object(engine, "ensure_jmeter", self.jmeter),
                  mock.patch.object(P, "_persist_out_dir"),
                  mock.patch.object(P, "_persist_perf_history"),
                  mock.patch.object(P, "_queue_performance_refresh")):
            p.start()
            self.addCleanup(p.stop)

    def app(self, **values):
        return App(self.dir.name, **values)

    def test_trial_then_load(self):
        app = self.app()
        P._start_worker(app)
        self.trial.assert_called_once()
        self.run_.assert_called_once()
        self.assertTrue(app._perf_result.threshold_pass)
        self.assertFalse(app._perf_running)
        self.assertEqual(app._perf_history[0]["counting"], P._PERF_COUNTING)

    def test_every_run_reads_the_page_again(self):
        app = self.app()
        P._start_worker(app)
        app._perf_users = "7"
        app._perf_running = True
        P._start_worker(app)
        self.assertEqual([c.args[2].users for c in self.run_.call_args_list], [5, 7])

    def test_failed_trial_stops_before_the_load(self):
        self.trial.return_value = _result(False, errors=1, failures=(
            FailureGroup("GET /a", "500", "Server Error", 1),))
        app = self.app()
        P._start_worker(app)
        self.run_.assert_not_called()
        self.assertFalse(app._perf_running)
        self.assertIs(app._perf_trial, self.trial.return_value)

    def test_start_anyway_skips_the_trial(self):
        P._start_worker(self.app(), skip_trial=True)
        self.trial.assert_not_called()
        self.run_.assert_called_once()

    def test_big_load_waits_for_a_yes(self):
        for values in ({"_perf_users": "50"}, {"_perf_duration": "1800"},
                       {"_perf_remote_hosts": "10.0.0.5"}):
            app = self.app(**values)
            P._start_worker(app)
            self.assertEqual(len(app.dialogs), 1, values)
            self.assertFalse(app._perf_running)
            self.assertIn("shop.test", " ".join(_texts(app.dialogs[0])))
        self.trial.assert_not_called()
        self.run_.assert_not_called()

    def test_the_yes_runs_what_was_asked_about(self):
        app = self.app(_perf_remote_hosts="10.0.0.5")
        P._start_worker(app)
        app._perf_remote_hosts, app._perf_users = "10.9.9.9", "900"
        yes = app.dialogs[0].actions[1]
        with mock.patch.object(P, "_refresh_performance"), \
                mock.patch.object(P.threading, "Thread") as thread:
            next(n for n in _walk(yes) if getattr(n, "on_click", None)).on_click(None)
        P._job_worker(*thread.call_args.kwargs["args"])
        self.assertEqual(self.run_.call_args.kwargs["remote_hosts"], "10.0.0.5")
        self.assertEqual(self.run_.call_args.args[2].users, 5)

    def test_the_page_says_why_nothing_ran(self):
        app = self.app(_perf_har_path="")
        P._start_worker(app)
        self.assertEqual(app._perf_notice[0], "pfx_no_requests")
        self.jmeter.return_value = ""
        for java, key in ((True, "pfx_no_jmeter"), (False, "pfx_no_java")):
            app = self.app()
            with mock.patch.object(engine, "_has_java", return_value=java):
                P._start_worker(app)
            self.assertEqual(app._perf_notice[0], key)
        self.run_.assert_not_called()

    def test_stop_during_the_trial(self):
        self.trial.side_effect = P.PerfRunCancelled("x")
        app = self.app()
        P._start_worker(app)
        self.run_.assert_not_called()
        self.assertEqual(app._perf_notice[0], "perf_cancelled")
        self.assertFalse(app._perf_running)


class ResultOnThePage(unittest.TestCase):
    def test_sentence_agrees_with_the_badge(self):
        profile = LoadProfile(thresholds={"p95_ms": 200, "p99_ms": 100})
        res = _result(False)
        self.assertEqual(P._verdict_text(res, profile),
                         strings.t("pfx_over_p99_ms", got="120", limit="100"))
        self.assertEqual(P._verdict_text(_result(p99_ms=90), profile), strings.t("pfx_verdict_pass"))

    def test_charts_and_reasons_are_shown(self):
        res = _result(False, errors=3, timeline=(
            TimePoint(0, 5, 50, 0, 80, 5), TimePoint(5, 5, 50, 3, 300, 5),
            TimePoint(10, 5, 50, 0, 90, 5)),
            failures=(FailureGroup("GET /a", "503", "Unavailable", 3),))
        t = _texts(ft.Column(P._result_parts(res, LoadProfile(thresholds={"error_rate": .01}))))
        for want in (strings.t("pfx_badge_fail"), strings.t("pfx_chart_time"),
                     strings.t("pfx_chart_rps"), "GET /a", "× 3"):
            self.assertIn(want, t)

    def test_a_request_keeps_its_order_in_arabic(self):
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)
        strings.set_ui_lang("ar")
        slow = [RequestStat("GET /", 5, 0, 10, 20, 5, 30)]
        self.assertIn("\u2066GET /\u2069", _texts(P._slowest_rows(slow)))
        self.assertIn("\u2066GET /\u2069", _texts(P._failure_rows([FailureGroup("GET /", "500", "", 1)])))


class RunBar(unittest.TestCase):
    """Nothing on the page animates during a run: the bar and the time move once a second."""
    def test_the_bar_follows_the_planned_time_of_the_load(self):
        for stage, now, share in (("prepare", 1040, 0), ("trial", 1040, 0), ("load", 980, 0), ("load", 1040, .75), ("load", 1060, 1),
                                  ("load", 1090, 1)):       # longer than planned: full, never an animated bar
            app = mock.Mock(spec=["_perf_ends", "_perf_load_s", "_perf_stage"], _perf_ends=1060, _perf_load_s=80, _perf_stage=stage)
            with mock.patch.object(P.time, "time", return_value=now):
                self.assertEqual(P._load_share(app), share)

    def test_they_move_from_the_first_stage_to_the_end_of_the_run(self):
        with tempfile.TemporaryDirectory() as d:
            app, seen = App(d, _perf_running=True, _perf_stage="prepare", _perf_load_s=10, _perf_ends=0), []
            app._perf_bar, app._perf_clock = mock.Mock(), mock.Mock()
            now = [1000.0]

            def sleep(seconds):
                seen.append((app._perf_stage, app._perf_clock.value, round(app._perf_bar.value, 1)))
                now[0] += seconds
                if len(seen) == 2:
                    app._perf_stage, app._perf_ends = "load", now[0] + 1
                app._perf_running = len(seen) < 5
            with mock.patch.multiple(P.time, sleep=sleep, time=lambda: now[0]):
                P._move_run_bar(app)
        self.assertEqual(seen, [("prepare", "0:00", 0), ("prepare", "0:01", 0), ("load", "0:02", .9), ("load", "0:03", 1), ("load", "0:04", 1)])
        self.assertEqual(app._perf_bar.update.call_count, 5)

    def test_a_second_run_ends_the_first_ones_timer(self):
        with tempfile.TemporaryDirectory() as d:
            app, naps = App(d, _perf_running=True, _perf_stage="prepare"), []
            app._perf_bar, app._perf_clock = mock.Mock(), mock.Mock()

            def sleep(seconds):
                naps.append(seconds)
                app._perf_began = -1.0
            with mock.patch.object(P.time, "sleep", sleep):
                P._move_run_bar(app)
        self.assertEqual(naps, [1])


if __name__ == "__main__":
    unittest.main()
