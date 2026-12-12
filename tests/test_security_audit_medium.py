"""Regression tests for the medium findings of the 2026-12 security audit."""
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class DetailedReportEscaping(unittest.TestCase):
    def test_esc_encodes_single_quote(self):
        import automation_targets as A
        js = A._REPORT_MAILER_JS
        body = js[js.index("function esc(v) {"):]
        body = body[:body.index("}")]
        self.assertIn(".replace(/'/g, '&#39;')", body)
        self.assertIn("src='\" + esc(src) + \"'", _read("automation_targets.py"))


class TenantAdminScoping(unittest.TestCase):
    def setUp(self):
        self.src = _read("supabase", "functions", "tenant-admin", "index.ts")

    def test_memberships_are_never_unfiltered(self):
        self.assertNotIn("if (pids.size) projectMembers", self.src)
        self.assertNotIn("if (tids.size) teamMembers", self.src)
        self.assertIn('projectMembers = projectMembers.in("project_id", [...pids]);', self.src)
        self.assertIn('teamMembers = teamMembers.in("team_id", [...tids]);', self.src)
        self.assertIn("pids.size ? projectMembers : none, tids.size ? teamMembers : none", self.src)

    def test_avatar_path_must_be_the_callers_own(self):
        self.assertIn("function ownAvatarPath(user: User, path: unknown): string", self.src)
        self.assertIn("signedAsset(admin, ownAvatarPath(caller, metadata.avatar_path))", self.src)
        block = self.src[self.src.index('if (action === "remove_avatar")'):]
        block = block[:block.index(".remove([path])")]
        self.assertIn("const path = ownAvatarPath(caller, before.avatar_path);", block)


class RemoteRunsMigration(unittest.TestCase):
    def test_policies(self):
        sql = _read("supabase", "migrations", "20261212000000_remote_runs_access_hardening.sql")
        self.assertIn("(project_id is not null and private.current_user_has_project_access(project_id))", sql)
        self.assertIn("(r.project_id is not null and private.current_user_has_project_access(r.project_id))", sql)
        self.assertEqual(sql.count("not (select private.current_user_is_revoked())"), 2)
        self.assertGreaterEqual(sql.count("private.current_user_can_run()"), 3)
        self.assertIn("?| array['act.run', 'act.automation']", sql)


class WebModeSession(unittest.TestCase):
    def test_web_mode_never_restores_cached_session(self):
        src = _read("main.py")
        block = src[src.index("_web_mode = _os.environ.get(\"WEB_MODE\""):]
        block = block[:block.index("auth.acquire_silent()")]
        self.assertIn("and not _web_mode", block)

    def test_web_server_binds_loopback(self):
        src = _read("main.py")
        self.assertIn('ft.run(main, view=ft.AppView.WEB_BROWSER, host="127.0.0.1")', src)


class AzureClientPerAccount(unittest.TestCase):
    def test_switch_drops_previous_client(self):
        import engine as E
        saved = (E._wit_client, E._test_client, E._sdk_identity, E.AZURE_ORG, E.AZURE_PAT)
        try:
            E.reset_session_credentials("orgA", "patA")
            E._wit_client, E._sdk_identity = object(), ("orgA", "patA")
            self.assertTrue(E.azure_sdk_ready())
            E.AZURE_ORG = "orgB"          # set_credentials path, no reset
            self.assertFalse(E.azure_sdk_ready())
            E.AZURE_ORG = "orgA"
            E.reset_session_credentials("orgB", "patB")
            self.assertIsNone(E._wit_client)
            self.assertFalse(E.azure_sdk_ready())
        finally:
            (E._wit_client, E._test_client, E._sdk_identity, E.AZURE_ORG, E.AZURE_PAT) = saved

    def test_backend_reconnects_for_other_account(self):
        from tracker.azure import AzureBackend
        eng = mock.MagicMock()
        eng.azure_sdk_ready.return_value = False
        b = AzureBackend.__new__(AzureBackend)
        b._e = eng
        b._ensure_sdk()
        eng.connect_azure_sdk.assert_called_once_with(None)


class StrictTrackerHosts(unittest.TestCase):
    def test_backslash_and_spaces_rejected(self):
        from tracker.errors import NotConfigured
        from tracker.jira_zephyr import validate_site_url
        from tracker.testrail import validate_testrail_url
        for bad in ("https://evil.example\\.atlassian.net", "https://a b.atlassian.net",
                    "https://evil.example%5C.atlassian.net"):
            with self.assertRaises(NotConfigured, msg=bad):
                validate_site_url(bad)
        with self.assertRaises(NotConfigured):
            validate_testrail_url("https://evil.example\\.testrail.io")
        self.assertEqual(validate_site_url("Team.atlassian.net"), "https://team.atlassian.net")
        self.assertEqual(validate_testrail_url("org.testrail.io"), "https://org.testrail.io")


if __name__ == "__main__":
    unittest.main()
