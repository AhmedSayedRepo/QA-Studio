"""The MCP server: what Claude can ask, what it gets, and that no key,
password or typed value ever leaves."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth_supabase as auth  # noqa: E402
import backend_setup as B  # noqa: E402
import claude_link  # noqa: E402
import mcp_server as M  # noqa: E402
import store  # noqa: E402
from test_bug_report import Folder, a_test  # noqa: E402

NEW = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                 "io.modelcontextprotocol/clientCapabilities": {}}}
SECRETS = {"pat": "PAT-abcdef", "jira_token": "JT-123456", "keys": {"openai": "sk-openai-1"},
           "auto_login_pass": "Passw0rd!", "gmail": "app-pass-1"}


def ask(method, params=None, id=1):
    return M.answer({"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}})


class Protocol(unittest.TestCase):
    def test_a_client_with_the_handshake(self):
        r = ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {}})["result"]
        self.assertEqual(r["protocolVersion"], "2025-06-18")
        self.assertIn("tools", r["capabilities"])
        self.assertIsNone(M.answer({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(ask("ping")["result"], {})
        self.assertEqual(ask("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"], "2025-11-25")

    def test_a_client_without_the_handshake(self):
        r = ask("server/discover", NEW)["result"]
        self.assertIn("2026-07-28", r["supportedVersions"])
        for r in (r, ask("tools/list", NEW)["result"]):
            self.assertEqual(r["resultType"], "complete")
            self.assertIn("ttlMs", r)
            self.assertEqual(r["cacheScope"], "private")
        old = {"_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}}
        self.assertEqual(ask("tools/list", old)["error"]["code"], -32022)

    def test_every_tool_is_read_only_but_those_that_answer_or_start_something(self):
        tools = ask("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["list_projects", "list_stories", "get_run", "explain_failure",
                                                    "explore_question", "explore_answer", "run_tests", "generate_cases",
                                                    "save_cases", "create_bug", "check_work", "stop_work"])
        self.assertEqual([t["name"] for t in tools if not t["annotations"]["readOnlyHint"]],
                         ["explore_answer", "run_tests", "generate_cases", "save_cases", "create_bug", "stop_work"])

    def test_what_is_not_a_request(self):
        self.assertEqual(ask("tools/call", {"name": "delete_all"})["error"]["code"], -32602)
        self.assertEqual(ask("nothing/here")["error"]["code"], -32601)
        self.assertEqual(M.answer([1])["error"]["code"], -32600)
        for bad in ({"name": "explain_failure", "arguments": {"number": "1"}},
                    {"name": "explain_failure", "arguments": {}},
                    {"name": "get_run", "arguments": {"path": "C:/"}}):
            self.assertTrue(ask("tools/call", bad)["result"]["isError"])

    def test_over_a_pipe_nothing_else_is_written(self):
        lines = b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\nnot json\n\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
        done = subprocess.run([sys.executable, os.path.join(ROOT, "mcp_server.py")], input=lines,
                              capture_output=True, timeout=60, cwd=tempfile.gettempdir())
        out = [json.loads(x) for x in done.stdout.splitlines()]
        self.assertEqual([x.get("id") for x in out], [1, None, 2])
        self.assertEqual(out[1]["error"]["code"], -32700)


class Tools(Folder):
    def setUp(self):
        super().setUp()
        self.creds = dict(SECRETS, backend="jira_zephyr", last_project_jira_zephyr="SS", auto_local_path=self.dir,
                          auto_target="playwright")
        self.user = {"id": "u1", "role": "Member"}
        for target, name, value in ((auth, "configured", lambda: True), (auth, "_reload_session_from_cache", lambda: {}),
                                    (auth, "current_user", lambda: self.user), (auth, "recovery_pending", lambda: False),
                                    (store, "set_user", mock.Mock()), (store, "load", lambda: self.creds)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def call(self, name, **args):
        r = ask("tools/call", {"name": name, "arguments": args})["result"]
        text = r["content"][0]["text"]
        return text if r.get("isError") else json.loads(text)

    def test_the_last_run_and_one_failure(self):
        self.write(a_test(), a_test(title="Fine", status="passed", error="", failed_step=None))
        run = self.call("get_run")
        self.assertEqual((run["framework"], run["totals"]["failed"], run["totals"]["total"]), ("Playwright", 1, 2))
        self.assertEqual((run["failed_tests"][0]["number"], run["failed_tests"][0]["test"]), (1, "Pays"))
        one = self.call("explain_failure", number=1)
        self.assertIn(one["verdict"], ("app_bug", "test_problem", "environment", "unknown"))
        self.assertEqual(one["story_id"], "SS-12")
        self.assertTrue(one["steps"][1].endswith('Click "Pay"'))
        self.assertIn("1", self.call("explain_failure", number=9))

    def test_typed_values_page_text_and_keys_stay_on_the_pc(self):
        self.write(a_test(steps=["Step 1 \u00b7 Type \"Passw0rd!\" into \"Password\"", "Step 1 \u00b7 Type \"a@b.com\" into \"Email\"",
                                 "Step 2 \u00b7 Verify: 10 USD"], error="Error: JT-123456 PAT-abcdef sk-openai-1",
                          title="Pays \u00b7 card 4111 1111 1111 1111", page=["button: Pay JT-123456"]))
        text = json.dumps([self.call("get_run"), self.call("explain_failure", number=1)])
        for private in ("Passw0rd!", "a@b.com", "JT-123456", "PAT-abcdef", "sk-openai-1", "4111", self.dir, "shot.png"):
            self.assertNotIn(private, text)

    def test_the_screenshot_is_only_named_as_existing(self):
        self.write(a_test())
        self.assertIs(self.call("explain_failure", number=1)["has_screenshot"], True)

    def test_no_run_yet(self):
        self.assertIn("run", self.call("get_run").lower())

    def test_signed_out_gets_nothing(self):
        self.write(a_test())
        self.user = None
        for name, args in (("get_run", {}), ("list_projects", {}), ("list_stories", {}), ("explain_failure", {"number": 1})):
            self.assertIn("sign in", self.call(name, **args).lower())

    def test_the_accounts_own_permissions_apply(self):
        self.write(a_test())
        self.user = {"id": "u1", "role": "Member", "caps": ["nav.setup"]}
        self.assertIn("permission", self.call("get_run").lower())
        self.assertIn("permission", self.call("list_projects").lower())

    def test_projects(self):
        with mock.patch.object(B, "list_projects_for_backend", lambda app, name: [{"key": "SS", "name": "Shop"}]):
            self.assertEqual(self.call("list_projects"),
                             {"tracker": B.label_for("jira_zephyr"), "projects": [{"key": "SS", "name": "Shop"}], "last_used": "SS"})

    def sprints(self):
        return [{"name": "Sprint 1", "path": "1", "id": "1", "state": "closed", "label": "Sprint 1", "start_date": "", "finish_date": ""},
                {"name": "Sprint 2", "path": "2", "id": "2", "state": "active", "label": "Sprint 2", "start_date": "", "finish_date": ""}]

    def test_stories_of_the_running_sprint_or_a_named_one(self):
        asked = []
        with mock.patch.object(B, "fetch_sprints", lambda app, p: self.sprints()), \
                mock.patch.object(B, "item_url", lambda app, i, p=None: "https://t.test/%s" % i), \
                mock.patch.object(B, "fetch_stories_in_sprint", lambda app, path, p: asked.append((path, p)) or [{"id": "SS-1", "title": "Pay"}]):
            r = self.call("list_stories")
            self.assertEqual((r["project"], r["sprint"], r["stories"][0]["id"]), ("SS", "Sprint 2", "SS-1"))
            self.assertEqual(self.call("list_stories", project="OTHER", sprint="sprint 1")["sprint"], "Sprint 1")
            self.assertEqual(asked, [("2", "SS"), ("1", "OTHER")])
            self.assertIn("Sprint 2", self.call("list_stories", sprint="Sprint 9"))

    def test_azure_dates_pick_the_running_sprint(self):
        rows = [dict(name=n, start_date=a, finish_date=b) for n, a, b in
                (("Old", "2026-01-01", "2026-01-14"), ("Now", "2026-12-20", "2027-01-03"), ("Next", "2027-01-04", "2027-01-17"))]
        self.assertEqual(M._running(rows, "2026-12-30")["name"], "Now")
        self.assertEqual(M._running(rows[:1], "2026-12-30")["name"], "Old")
        self.assertIsNone(M._running([], "2026-12-30"))

    def test_a_tracker_error_does_not_quote_a_key(self):
        def fail(app, name):
            raise RuntimeError("401 for token JT-123456")
        with mock.patch.object(B, "list_projects_for_backend", fail):
            text = self.call("list_projects")
        self.assertIn("401", text)
        self.assertNotIn("JT-123456", text)


class Extension(unittest.TestCase):
    def test_the_bundle_runs_this_copy_and_holds_no_secret(self):
        with tempfile.TemporaryDirectory() as d:
            path = claude_link.build(d)
            with zipfile.ZipFile(path) as z:
                manifest = json.loads(z.read("manifest.json"))
                z.extractall(os.path.join(d, "x"))
            self.assertEqual(manifest["name"], "qa-studio")
            self.assertEqual([t["name"] for t in manifest["tools"]], [t["name"] for t in M.TOOLS])
            run = manifest["server"]["mcp_config"]
            args = [a.replace("${__dirname}", os.path.join(d, "x")) for a in run["args"]]
            done = subprocess.run([run["command"]] + args, input=b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n',
                                  capture_output=True, timeout=60)
            self.assertEqual(json.loads(done.stdout)["result"], {})

    def test_the_config_for_other_apps(self):
        entry = json.loads(claude_link.config())["mcpServers"]["qa-studio"]
        self.assertTrue(entry["args"][-1].endswith("mcp_server.py"))


del Folder

class AfterAnUpdate(unittest.TestCase):
    """Claude's app keeps the server running while QA Studio is updated."""

    def test_it_uses_the_new_files(self):
        with tempfile.TemporaryDirectory() as d:
            def put(name, text):
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write(text)
            with open(os.path.join(ROOT, "mcp_server.py"), encoding="utf-8") as f:
                code = f.read() + "\n"
            # a small tool in place of the real ones, which need an account
            fake = "def call(name, args):\n    import claude_writer\n    return {'said': claude_writer.SAID, 'server': %r}\n"
            end = 'if __name__ == "__main__":'
            put("mcp_server.py", code.replace(end, fake % "old" + end))
            put("claude_writer.py", "SAID = 'old'\n")
            put("start.py", claude_link._LAUNCHER % (repr(os.path.join(d, "mcp_server.py")), repr(d)))
            p = subprocess.Popen([sys.executable, "-B", os.path.join(d, "start.py")], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

            def said():
                p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_run"}}).encode() + b"\n")
                p.stdin.flush()
                r = json.loads(p.stdout.readline())["result"]
                return r["said"], r["server"]
            try:
                self.assertEqual(said(), ("old", "old"))
                put("claude_writer.py", "SAID = 'newer'\n")
                self.assertEqual(said(), ("newer", "old"))
                put("mcp_server.py", "half a fi le")            # the update is still writing
                self.assertEqual(said(), ("newer", "old"))
                put("mcp_server.py", code.replace(end, fake % "newer" + end))
                self.assertEqual(said(), ("newer", "newer"))
                put("claude_writer.py", "SAID = 'the newest'\n")
                self.assertEqual(said(), ("the newest", "newer"))
            finally:
                p.stdin.close()
                p.wait(10)
                p.stdout.close()


if __name__ == "__main__":
    unittest.main()
