"""Another account that signs in without a restart must not see, or save as its
own, what the first one did on the Performance page."""
import copy
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import engine as E
    import main
    import performance as P
    import store
    from perf.ports import PerfRunCancelled
    from tests.test_performance_run import OneRunButton as _Run, _result
except ModuleNotFoundError as ex:                      # pragma: no cover
    raise unittest.SkipTest(str(ex))


SAVE = (P._persist_perf_history, P._persist_out_dir)


class TwoAccounts(_Run):
    def setUp(self):
        super().setUp()
        base = {"keys": {}, "theme": main.T.MODE}
        self.saved = {"omar": dict(base), "mona": dict(base, perf_history=[{"id": "m1", "p95": 1}], perf_baseline={"id": "m0"}), None: dict(base)}
        self.who = None

        def save(creds):
            self.saved[self.who] = copy.deepcopy(creds)
        for p in (mock.patch.object(store, "set_user", lambda uid: setattr(self, "who", uid)),
                  mock.patch.object(store, "load", lambda: copy.deepcopy(self.saved[self.who])),
                  mock.patch.object(store, "save", save), mock.patch.object(E, "set_current_user"),
                  mock.patch.object(P, "_persist_perf_history", SAVE[0]), mock.patch.object(P, "_persist_out_dir", SAVE[1])):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(E.clear_stop)
        self.studio = main.QAStudio.__new__(main.QAStudio)
        self.studio.__dict__.update(vars(self.app()))
        self.studio.page, self.studio.ui_safe = mock.MagicMock(), lambda fn: fn()
        self.studio._persist_theme = self.studio._refresh_org_settings = self.studio._refresh_identity_visuals = lambda *a: None
        self.studio.render = lambda *a, **k: None
        page = {k: v for k, v in vars(self.studio).items() if k.startswith("_perf_")}
        self.sign_in("omar")
        self.studio.__dict__.update(page, _perf_cancel_event=threading.Event())     # what Omar fills in on the page

    def sign_in(self, uid):
        self.studio.user = {"id": uid} if uid else None
        self.studio._switch_user_creds()

    def test_history_and_baseline_are_each_accounts_own(self):
        app = self.studio
        P._ensure_perf_history(app)
        P._start_worker(app)
        app._perf_baseline = dict(app._perf_history[0])
        P._persist_perf_history(app)
        omars = copy.deepcopy(self.saved["omar"])
        self.assertEqual(len(omars["perf_history"]), 1)
        self.sign_in(None)
        self.sign_in("mona")
        P._ensure_perf_history(app)
        self.assertEqual(([h["id"] for h in app._perf_history], app._perf_baseline), (["m1"], {"id": "m0"}))
        P._persist_perf_history(app)
        self.assertEqual([h["id"] for h in self.saved["mona"]["perf_history"]], ["m1"])
        self.sign_in("omar")
        P._ensure_perf_history(app)
        self.assertEqual((app._perf_history, app._perf_baseline), (omars["perf_history"], omars["perf_baseline"]))

    def test_nothing_else_of_the_page_stays(self):
        app = self.studio
        app._perf_curl, app._perf_login_curl, app._perf_email_to = "curl -H 'Authorization: x'", "curl", "omar@shop.test"
        P._start_worker(app)
        self.assertTrue(app._perf_result)
        self.sign_in("mona")
        self.assertEqual([k for k in vars(app) if k.startswith("_perf_")], [])

    def test_a_run_that_still_goes_on_stops_and_leaves_nothing(self):
        for says_cancelled in (True, False):        # JMeter may also just have finished
            app, inside, go = self.studio, threading.Event(), threading.Event()
            self.addCleanup(go.set)
            self.sign_in("omar")
            app._perf_har_path, app._perf_out_dir = os.path.join(self.dir.name, "j.har"), os.path.join(self.dir.name, "out")
            app._perf_running, app._perf_cancel_event = True, threading.Event()
            asked = []

            def run(*a, cancel_check=None, **k):
                inside.set()
                go.wait(5)
                asked.append(cancel_check())
                if says_cancelled:
                    raise PerfRunCancelled()
                return _result()
            self.run_.side_effect = run
            t = threading.Thread(target=P._start_worker, args=(app,), daemon=True)
            t.start()
            self.assertTrue(inside.wait(5))
            self.sign_in("mona")
            P._ensure_perf_history(app)
            before, monas = {k: v for k, v in vars(app).items() if k.startswith("_perf_")}, copy.deepcopy(self.saved["mona"])
            go.set()
            t.join(5)
            self.assertEqual(asked, [True])
            self.assertEqual({k: v for k, v in vars(app).items() if k.startswith("_perf_")}, before)
            self.assertEqual(self.saved["mona"], monas)

    def test_the_try_before_the_load_stops_too(self):
        app = self.studio
        self.trial.side_effect = lambda *a, **k: self.sign_in("mona") or _result()
        P._start_worker(app)
        self.run_.assert_not_called()
        self.assertEqual([k for k in vars(app) if k.startswith("_perf_")], [])

    def test_a_yes_to_a_big_load_of_the_first_account_starts_nothing(self):
        app = self.studio
        app._perf_users, asked = "500", []
        app._show_dialog, app._close_dialog = asked.append, lambda: None
        P._start_worker(app)
        self.sign_in("mona")
        asked[0].actions[-1].on_click(None)
        self.trial.assert_not_called()
        self.assertEqual([k for k in vars(app) if k.startswith("_perf_")], [])


class WhatAButtonStarted(TwoAccounts):
    def test_a_report_that_was_being_sent(self):
        """Its last line and its switch belong to the page that started it."""
        app = self.studio
        work = P._work(app)
        P._logline(work, "before")
        self.sign_in("mona")
        P._logline(work, "Emailed report to omar@shop.test.")
        work._perf_emailing = False
        P._persist_out_dir(work)
        P._refresh_performance(work)
        self.assertEqual([k for k in vars(app) if k.startswith("_perf_")], [])
        self.assertNotIn("perf_out_dir", self.saved["mona"])
        self.assertEqual([x["msg"] for x in work._perf_log][-2:], ["before", "Emailed report to omar@shop.test."])

    def test_every_thread_of_the_page_is_tied_to_its_account(self):
        import inspect
        import re
        code = inspect.getsource(P)
        for target, args in re.findall(r"Thread\(target=(\w+)(?:, args=\((.*?)\), daemon)?", code):
            if target != "work":
                self.assertRegex(args, r"^(_work\(app\)|app, job)", target)
        self.assertNotIn("def work():", code[code.index("def screen(app"):])


for _name in [n for n in dir(_Run) if n.startswith("test_")]:       # only its helpers are wanted here
    setattr(TwoAccounts, _name, None)
for _name in [n for n in vars(TwoAccounts) if n.startswith("test_") and vars(TwoAccounts)[n]]:
    setattr(WhatAButtonStarted, _name, None)
del _Run


if __name__ == "__main__":
    unittest.main()
