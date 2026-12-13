"""Remote runs on Jira + Zephyr (and the other non-Azure trackers):
Sync uploads tracker settings, Run remotely sends exact refs, the worker
builds the tracker ops from the user's Vault credentials."""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

LANGS = ("en", "ar", "fr", "tr", "es", "de", "nl")


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Strings(unittest.TestCase):
    def test_notes_and_messages_in_all_languages(self):
        import release_notes
        import strings
        keys = ("upd_note_mobile_fingerprint_idle", "upd_note_desktop_saved_logins",
                "upd_note_jira_connect_sync", "au_msg_connect_ai_first_sync",
                "au_msg_sync_tracker_ok")
        for k in keys[:3]:
            self.assertIn(k, release_notes.PENDING_RELEASE_NOTE_KEYS)
        prev = strings.UI_LANG
        try:
            for lang in LANGS:
                strings.set_ui_lang(lang)
                for k in keys:
                    self.assertNotEqual(strings.t(k), k, (lang, k))
        finally:
            strings.set_ui_lang(prev)


class _Resp:
    def __init__(self, status=201, body=None):
        self.status_code = status
        self._body = body if body is not None else [{"id": "run-1"}]
        self.text = ""

    def json(self):
        return self._body


class AppSide(unittest.TestCase):
    def _patches(self, A, client):
        return [mock.patch.object(A, "configured", return_value=True),
                mock.patch.object(A, "access_token", return_value="a.b.c"),
                mock.patch.object(A, "user_id", return_value="u1"),
                mock.patch.object(A, "resolve_current_org_project", return_value=None),
                mock.patch.object(A, "current_org_id", return_value=""),
                mock.patch.object(A, "_client", return_value=client)]

    def test_enqueue_jira_run_sends_exact_refs(self):
        import auth_supabase as A
        client = mock.Mock()
        client.post.return_value = _Resp()
        ps = self._patches(A, client)
        for p in ps:
            p.start()
        try:
            A.enqueue_remote_run("steps", "QA", "10045", ["10101", "QA-7"],
                                 backend="jira_zephyr")
        finally:
            for p in ps:
                p.stop()
        row = client.post.call_args.kwargs["json"]
        self.assertEqual(row["plan_id"], 10045)
        self.assertEqual(row["story_ids"], [10101, 0])
        self.assertEqual(row["params"], {"backend": "jira_zephyr", "plan_ref": "10045",
                                         "story_refs": ["10101", "QA-7"]})

    def test_enqueue_azure_run_unchanged(self):
        import auth_supabase as A
        client = mock.Mock()
        client.post.return_value = _Resp()
        ps = self._patches(A, client)
        for p in ps:
            p.start()
        try:
            A.enqueue_remote_run("titles", "QA", 12, [3, "4"], backend="azure")
        finally:
            for p in ps:
                p.stop()
        row = client.post.call_args.kwargs["json"]
        self.assertEqual((row["plan_id"], row["story_ids"]), (12, [3, 4]))
        self.assertNotIn("params", row)

    def test_sync_tracker_sends_only_known_keys_and_nonempty_tokens(self):
        import auth_supabase as A
        client = mock.Mock()
        client.post.return_value = _Resp(204, [])
        ps = self._patches(A, client)
        for p in ps:
            p.start()
        try:
            ok, _ = A.sync_tracker_credentials("jira_zephyr", {
                "jira_site": "https://x.atlassian.net", "jira_email": "a@b.c",
                "jira_token": "tok", "zephyr_token": " ", "pat": "azure-pat",
                "keys": {"openai": "k"}})
        finally:
            for p in ps:
                p.stop()
        self.assertTrue(ok)
        body = client.post.call_args.kwargs["json"]
        self.assertTrue(client.post.call_args.args[0].endswith("/rpc/set_my_tracker_credentials"))
        self.assertEqual(body["p_backend"], "jira_zephyr")
        self.assertEqual(body["p_config"], {"jira_site": "https://x.atlassian.net",
                                            "jira_email": "a@b.c"})
        self.assertEqual(body["p_secrets"], {"jira_token": "tok"})


class Worker(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"SUPABASE_URL": "https://x.supabase.co",
                                                "SUPABASE_SERVICE_ROLE_KEY": "sb_secret_x",
                                                "RUN_ID": "r1"})
        self.env.start()
        sys.modules.pop("run_worker", None)
        import run_worker
        self.W = run_worker

    def tearDown(self):
        self.env.stop()
        sys.modules.pop("run_worker", None)

    def test_azure_runs_need_no_tracker_app(self):
        self.assertIsNone(self.W._tracker_app({"params": None, "created_by": "u"}))

    def test_tracker_app_from_vault(self):
        row = [{"tracker_backend": "jira_zephyr",
                "tracker_config": {"jira_site": "https://x.atlassian.net"},
                "tracker_secrets": {"jira_token": "t", "zephyr_token": "z"}}]
        with mock.patch.object(self.W, "_sb", return_value=row) as sb:
            app = self.W._tracker_app({"params": {"backend": "jira_zephyr"},
                                       "created_by": "u1", "project": "QA"})
        self.assertEqual(sb.call_args.args[1], "rpc/worker_get_tracker_credentials")
        self.assertEqual(app.creds, {"backend": "jira_zephyr",
                                     "jira_site": "https://x.atlassian.net",
                                     "jira_token": "t", "zephyr_token": "z"})
        self.assertEqual(app.project, "QA")

    def test_backend_mismatch_aborts(self):
        row = [{"tracker_backend": "testrail", "tracker_config": {}, "tracker_secrets": {}}]
        with mock.patch.object(self.W, "_sb", return_value=row):
            with self.assertRaises(SystemExit):
                self.W._tracker_app({"params": {"backend": "jira_zephyr"},
                                     "created_by": "u1"})


class Migration(unittest.TestCase):
    def test_worker_function_is_service_role_only(self):
        sql = _read("supabase", "migrations",
                    "20261213000000_remote_runs_tracker_credentials.sql")
        self.assertIn("revoke all on function public.worker_get_tracker_credentials(uuid) "
                      "from public, anon, authenticated", sql)
        self.assertIn("grant execute on function public.worker_get_tracker_credentials(uuid) "
                      "to service_role", sql)


if __name__ == "__main__":
    unittest.main()
