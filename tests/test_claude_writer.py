"""Explore the site with Claude as the writer: the app's questions go to Claude
through the MCP server, and its answers come back. Both ends run for real here,
over the files between them; only the account is a stand-in."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth_supabase as auth  # noqa: E402
import claude_writer as W  # noqa: E402
import mcp_server as M  # noqa: E402
import site_explorer as X  # noqa: E402
import store  # noqa: E402
from test_site_explorer import HOME, S, case  # noqa: E402

ASK = 'Write.\n\nAnswer with one JSON object only:\n{"cases": [{"title": "..."}]}\n'


class Bridge(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        self.user, self.stop = {"id": "u1", "role": "Member"}, False
        self.creds = {"auto_login_pass": "Passw0rd!"}
        for target, name, value in ((auth, "configured", lambda: True), (auth, "_reload_session_from_cache", lambda: {}),
                                    (auth, "current_user", lambda: self.user), (auth, "recovery_pending", lambda: False),
                                    (store, "set_user", mock.Mock()), (store, "load", lambda: self.creds),
                                    (store, "CRED_FILE", os.path.join(folder.name, "creds_u1.dat")), (W, "WAIT", .6)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def writer(self, **kw):
        w = W.Writer(lambda: self.stop, **kw)
        self.addCleanup(w.finish, "")
        return w

    def asking(self, w, prompt=ASK):
        """ask() as the app runs it: in the background, waiting for Claude."""
        got = []
        t = threading.Thread(target=lambda: got.append(w.ask(prompt)), daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        self.addCleanup(setattr, self, "stop", True)
        return t, got

    def call(self, name, **args):
        r = M.answer({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})["result"]
        text = r["content"][0]["text"]
        return text if r["isError"] else json.loads(text)

    def test_a_question_reaches_claude_and_its_answer_comes_back(self):
        seen = []
        w = self.writer(on_seen=lambda: seen.append(1))
        t, got = self.asking(w)
        q = self.call("explore_question")
        self.assertEqual((q["status"], q["question"]), ("question", ASK))
        self.assertEqual(self.call("explore_question")["question_id"], q["question_id"])     # asked twice, the same one
        after = self.call("explore_answer", question_id=q["question_id"], answer={"cases": [{"title": "دفع"}]})
        t.join(5)
        self.assertEqual(json.loads(got[0]), {"cases": [{"title": "دفع"}]})
        self.assertEqual(after["status"], "working")
        self.assertEqual(seen, [1])
        w.finish("3 test cases")
        self.assertEqual(self.call("explore_question"), {"status": "done", "message": "3 test cases"})

    def test_the_next_question_comes_with_the_answer(self):
        w = self.writer()
        self.asking(w)
        q = self.call("explore_question")
        with mock.patch.object(W, "WAIT", 5):
            threading.Timer(.8, lambda: self.asking(w, "Second " + ASK)).start()
            after = self.call("explore_answer", question_id=q["question_id"], answer={"cases": []})
        self.assertEqual((after["status"], after["question"]), ("question", "Second " + ASK))

    def test_an_answer_as_text_is_read_too(self):
        t, got = self.asking(self.writer())
        q = self.call("explore_question")
        self.call("explore_answer", question_id=q["question_id"], answer='```json\n{"cases": [{"title": "A"}]}\n```')
        t.join(5)
        self.assertEqual(json.loads(got[0]), {"cases": [{"title": "A"}]})

    def test_a_wrong_answer_is_refused_and_the_question_stays(self):
        self.asking(self.writer())
        q = self.call("explore_question")
        for bad in ({"tests": []}, {"cases": "none"}, "sorry"):
            self.assertIn("cases", self.call("explore_answer", question_id=q["question_id"], answer=bad))
        self.assertIn("explore_question", self.call("explore_answer", question_id="old", answer={"cases": []}))
        self.assertIn("text", self.call("explore_answer", question_id=5, answer={"cases": []}))
        self.assertIn("object", self.call("explore_answer", question_id=q["question_id"], answer=5))
        self.assertIn("long", self.call("explore_answer", question_id=q["question_id"], answer={"cases": ["x" * W.MAX_ANSWER]}))
        self.assertEqual(self.call("explore_question")["question_id"], q["question_id"])

    def test_nothing_waits_when_the_app_is_not_exploring(self):
        self.assertIn("Explore the site", self.call("explore_question"))
        self.assertIn("explore_question", self.call("explore_answer", question_id="x", answer={"cases": []}))

    def test_a_question_of_an_app_that_was_closed_is_not_shown(self):
        self.asking(self.writer())
        self.call("explore_question")
        with mock.patch.object(W, "SILENT", -1):
            self.assertIn("Explore the site", self.call("explore_question"))

    def test_an_old_end_is_not_told_as_a_new_one(self):
        self.writer().finish("3 test cases")
        with mock.patch.object(W, "OLD", -1):
            self.assertIn("Explore the site", self.call("explore_question"))

    def test_stop_in_the_app_ends_the_wait(self):
        t, got = self.asking(self.writer())
        self.stop = True
        t.join(5)
        self.assertEqual(got, ["{}"])

    def test_an_answer_to_an_earlier_run_is_not_used(self):
        w = self.writer()
        self.asking(w)
        q = self.call("explore_question")
        W._write(W._path("answer"), {"id": "earlier", "value": {"cases": [{"title": "Old"}]}})
        self.assertEqual(self.call("explore_question")["question_id"], q["question_id"])

    def test_nothing_of_the_questions_stays_on_disk(self):
        w = self.writer()
        t, _ = self.asking(w, "The BRD text. " + ASK)
        q = self.call("explore_question")
        self.call("explore_answer", question_id=q["question_id"], answer={"cases": [{"title": "Secret case"}]})
        t.join(5)
        w.finish("done")
        left = "".join(open(os.path.join(self.dir, n), encoding="utf-8").read() for n in os.listdir(self.dir))
        self.assertNotIn("BRD", left)
        self.assertNotIn("Secret case", left)

    def test_the_account_and_its_permission_count_and_keys_stay(self):
        self.asking(self.writer(), "Uses Passw0rd! " + ASK)
        self.assertNotIn("Passw0rd!", self.call("explore_question")["question"])
        self.user = {"id": "u1", "role": "Member", "caps": ["nav.setup"]}
        self.assertIn("permission", self.call("explore_question"))
        self.user = None
        self.assertIn("sign in", self.call("explore_question"))
        self.assertIn("sign in", self.call("explore_answer", question_id="x", answer={"cases": []}))

    def test_only_the_answer_tool_writes(self):
        self.assertEqual([t["name"] for t in M.TOOLS if not t["annotations"]["readOnlyHint"]], ["explore_answer"])

    def test_claudes_cases_get_the_same_checks(self):
        """The whole question of site_explorer goes out, and an invented page is dropped."""
        pages = [{"url": S + "/", "title": "Shop", "headings": ["Welcome"], "menu": ["Orders"], "links": [], "forms": [], "buttons": []}]
        out, w = [], self.writer()
        t = threading.Thread(target=lambda: out.append(X.write_cases(pages, w.ask)), daemon=True)
        t.start()
        q = self.call("explore_question")
        self.assertIn(S + "/", q["question"])
        self.call("explore_answer", question_id=q["question_id"],
                  answer={"cases": [case("Good", HOME), case("Invented", ("Open %s/nowhere" % S, '"X" is shown'))]})
        t.join(5)
        self.assertEqual([c["title"] for c in out[0]["cases"]], ["Good"])
        self.assertEqual(out[0]["dropped"], 1)


if __name__ == "__main__":
    unittest.main()
