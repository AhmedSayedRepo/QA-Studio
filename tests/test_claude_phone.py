"""The last run in Claude on the phone: what leaves the PC, when, and what the
server answers with it."""
import json
import os
import shutil
import subprocess
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth_supabase as auth  # noqa: E402
import claude_phone as P  # noqa: E402
import store  # noqa: E402
import strings  # noqa: E402
from test_bug_report import Folder, a_test  # noqa: E402

try:
    import flet as ft
    import claude_phone_ui as U
    from test_failures_ui import walk
except Exception:  # pragma: no cover - flet is installed on dev PCs
    U = None

SECRETS = {"pat": "PAT-abcdef", "jira_token": "JT-123456", "auto_login_pass": "Passw0rd!"}


class Server:
    """Stands in for the claude-phone function."""
    def __init__(self):
        self.asked, self.status, self.down = [], 200, False

    def post(self, url, json=None, headers=None, timeout=None):
        if self.down:
            raise OSError("no network")
        self.asked.append((url, json, headers))
        body = {"ok": True, "key": "qas_1"} if self.status == 200 else {"error": "Not connected."}
        return types.SimpleNamespace(status_code=self.status, json=lambda: body)


class Phone(Folder):
    def setUp(self):
        super().setUp()
        self.server, self.token, self.creds, self.saved = Server(), "user-token", dict(SECRETS, auto_local_path=self.dir), []
        for target, name, value in ((auth, "configured", lambda: True), (auth, "access_token", lambda: self.token),
                                    (auth, "_client", lambda: self.server), (store, "load", lambda: self.creds),
                                    (store, "save", lambda d: self.saved.append(dict(d)))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_off_until_turned_on(self):
        self.write(a_test())
        said = []
        P.after_run(self.dir, lambda m, k: said.append(m))
        self.assertEqual((self.server.asked, said), ([], []))

    def test_turned_on_each_run_is_sent_as_the_signed_in_user(self):
        self.write(a_test(), a_test(title="Fine", status="passed", error="", failed_step=None))
        self.assertEqual(P.connect(self.creds), "qas_1")
        self.assertTrue(self.saved[-1][P.FLAG])
        self.assertNotIn("qas_1", json.dumps(self.saved))
        P.after_run(self.dir, lambda m, k: None)
        url, body, headers = self.server.asked[-1]
        self.assertTrue(url.endswith("/functions/v1/claude-phone"))
        self.assertEqual((body["action"], headers["Authorization"]), ("save", "Bearer user-token"))
        self.assertEqual((body["run"]["summary"]["totals"]["failed"], len(body["run"]["failures"])), (1, 1))
        self.assertEqual(body["run"]["failures"][0]["number"], 1)

    def test_what_stays_on_the_pc(self):
        self.write(a_test(steps=["Step 1 \u00b7 Type \"Passw0rd!\" into \"Password\"", "Step 1 \u00b7 Type \"a@b.com\" into \"Email\"",
                                 "Step 2 \u00b7 Verify: 10 USD"], error="Error: JT-123456 PAT-abcdef typed-only",
                          title="Pays \u00b7 card 4111 1111 1111 1111", page=["button: Pay JT-123456"]))
        text = json.dumps(P.snapshot(self.dir, self.creds, ("typed-only",)))
        for private in ("Passw0rd!", "a@b.com", "JT-123456", "PAT-abcdef", "typed-only", "4111", self.dir, "shot.png"):
            self.assertNotIn(private, text)

    def test_a_large_run_still_fits(self):
        self.write(*[a_test(title="T%d" % n) for n in range(40)])
        with mock.patch.object(P, "MAX_BYTES", 12000):
            data = P.snapshot(self.dir, self.creds)
        self.assertLessEqual(len(json.dumps(data).encode()), 12000)
        self.assertEqual(data["summary"]["totals"]["failed"], 40)

    def test_turning_off_keeps_the_switch_on_when_the_server_did_not_delete(self):
        self.creds[P.FLAG] = True
        self.server.down = True
        self.assertRaises(P.Failed, P.disconnect, self.creds)
        self.assertTrue(P.is_on(self.creds))
        self.server.down = False
        P.disconnect(self.creds)
        self.assertEqual((P.is_on(self.creds), self.server.asked[-1][1]), (False, {"action": "disconnect"}))

    def test_a_problem_never_fails_the_run(self):
        self.write(a_test())
        self.creds[P.FLAG] = True
        said = []
        for change in ({"down": True}, {"down": False, "status": 409}):
            self.server.__dict__.update(change)
            P.after_run(self.dir, lambda m, k: said.append(m))
        self.token = None
        P.after_run(self.dir, lambda m, k: said.append(m))
        self.assertEqual(len(said), 3)
        self.assertIn("Not connected", said[1])

    def test_no_run_yet(self):
        self.assertFalse(P.send(self.dir, self.creds))
        self.assertFalse(P.send("", self.creds))

    @unittest.skipIf(U is None, "flet not importable")
    def test_the_dialog(self):
        shown, errors = [], []
        app = types.SimpleNamespace(creds=self.creds, _show_dialog=shown.append, _close_dialog=lambda: None,
                                    _err=errors.append, _toast=lambda m: None, _bg=lambda f: f(), ui_safe=lambda f: f())

        def text():
            return " ".join(str(c.value) for c in walk(shown[-1]) if isinstance(c, ft.Text))
        U.open_dialog(app)
        self.assertIn(strings.t("set_phone_leaves"), text())
        self.assertEqual(self.server.asked, [])         # opening it sends nothing
        self.write(a_test())
        U._connect(app)
        self.assertIn("qas_1", text())
        self.assertIn("/functions/v1/claude-phone/mcp", text())
        self.assertEqual([b["action"] for _u, b, _h in self.server.asked], ["connect", "save"])
        U.open_dialog(app)
        self.assertNotIn("qas_1", text())
        U._off(app)
        self.assertFalse(P.is_on(self.creds))
        self.assertEqual(errors, [])

    def test_every_language_has_every_text(self):
        wanted = set(strings._CLAUDE_PHONE_I18N["en"])
        self.assertEqual(set(strings._CLAUDE_PHONE_I18N), set(strings._CLAUDE_LINK_I18N))
        for language, values in strings._CLAUDE_PHONE_I18N.items():
            self.assertEqual(set(values), wanted, language)


NODE = shutil.which("node")
RUN = """
import { answer, validRun } from %s;
const [row, messages, runs] = JSON.parse(process.argv[1]);
console.log(JSON.stringify([messages.map((m) => answer(m, row)), runs.map(validRun)]));
"""


@unittest.skipUnless(NODE, "Node.js isn't installed")
class Answers(unittest.TestCase):
    def ask(self, *messages, run=None, runs=()):
        path = "file://" + os.path.join(ROOT, "supabase", "functions", "claude-phone", "mcp.ts").replace("\\", "/")
        done = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", RUN % json.dumps(path),
                               json.dumps([{"run": run, "uploaded_at": "2026-12-31T00:00:00Z"}, list(messages), list(runs)])],
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        if "bad option" in done.stderr:
            self.skipTest("this Node.js can't read TypeScript")
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_protocol_and_the_two_tools(self):
        run = {"summary": {"totals": {"failed": 1}}, "failures": [{"number": 1, "error": "boom"}]}

        def msg(method, id=1, **params):
            return {"jsonrpc": "2.0", "id": id, "method": method, "params": params}

        def tool(name, **args):
            return msg("tools/call", name=name, arguments=args)
        new = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
        (hello, note, tools, summary, one, far, text, path, unknown, modern, bad), _ = self.ask(
            msg("initialize", protocolVersion="2025-06-18"), {"jsonrpc": "2.0", "method": "notifications/initialized"},
            msg("tools/list"), tool("get_run"), tool("explain_failure", number=1), tool("explain_failure", number=2),
            tool("explain_failure", number="1"), tool("get_run", path="/"), tool("list_stories"), msg("tools/list", _meta=new), [1], run=run)
        self.assertEqual(hello["result"]["protocolVersion"], "2025-06-18")
        self.assertIsNone(note)
        self.assertEqual([t["name"] for t in tools["result"]["tools"]], ["get_run", "explain_failure"])
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools["result"]["tools"]))
        self.assertEqual(json.loads(summary["result"]["content"][0]["text"])["uploaded_at"], "2026-12-31T00:00:00Z")
        self.assertEqual(json.loads(one["result"]["content"][0]["text"])["error"], "boom")
        for r in (far, text, path):
            self.assertTrue(r["result"]["isError"])
        self.assertEqual(unknown["error"]["code"], -32602)
        self.assertEqual(modern["result"]["resultType"], "complete")
        self.assertEqual(bad["error"]["code"], -32600)

    def test_nothing_uploaded_yet(self):
        (r,), _ = self.ask({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_run"}})
        self.assertTrue(r["result"]["isError"])

    def test_only_a_run_can_be_stored(self):
        good = {"summary": {}, "failures": []}
        _, ok = self.ask(runs=[good, {}, [], None, dict(good, extra=1), {"summary": {}, "failures": ["x"]},
                               {"summary": {}, "failures": [{}] * 201}])
        self.assertEqual(ok, [True] + [False] * 6)


del Folder

if __name__ == "__main__":
    unittest.main()
