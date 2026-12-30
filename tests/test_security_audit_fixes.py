"""Regression tests for the high findings of the 2026-12 security audit."""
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


def _fn(name):
    return _read("supabase", "functions", name, "index.ts")


class RevokeAccess(unittest.TestCase):
    def test_revoke_lowers_role_and_clears_caps(self):
        import auth_supabase as A
        with mock.patch.object(A, "_admin_post", return_value=(True, "")) as post:
            ok, _ = A.admin_revoke_access("u-1")
        self.assertTrue(ok)
        post.assert_called_once_with({"user_id": "u-1", "role": "Viewer", "caps": []})

    def test_server_ignores_role_of_revoked_account(self):
        for name in ("admin-users", "orgs", "org-settings"):
            src = _fn(name)
            self.assertIn("function isRevoked(", src, name)
        self.assertIn("(!callerIsSuper && !callerIsManager) || isRevoked(who.user)", _fn("admin-users"))
        self.assertIn("(!callerIsSuper && !callerIsManager) || isRevoked(who.user)", _fn("orgs"))
        settings = _fn("org-settings")
        for helper in ("function canWriteSettings(", "function isSuperAdmin("):
            body = settings[settings.index(helper):]
            body = body[:body.index("\n}\n")]
            self.assertIn("if (isRevoked(user)) return false;", body, helper)
        tenant = _fn("tenant-admin")
        self.assertIn("const callerRevoked = capsOf(caller)?.length === 0;", tenant)
        self.assertIn("isSuper = !callerRevoked && SUPER.has(callerRole)", tenant)
        self.assertIn("isAdmin = !callerRevoked && ADMINS.has(callerRole)", tenant)


class LifecycleGate(unittest.TestCase):
    def test_suspended_or_expired_callers_are_refused(self):
        for name in ("admin-users", "orgs", "org-settings"):
            src = _fn(name)
            self.assertIn('from("user_lifecycle")', src, name)
            serve = src[src.index("Deno.serve"):]
            gate = serve.index("if (!await isActive(admin, who.user.id))")
            # The gate runs before any privileged work of the handler.
            self.assertLess(gate, serve.index("try {"), name)


class InheritedSenderPassword(unittest.TestCase):
    def test_inherited_sender_secret_is_withheld(self):
        src = _fn("org-settings")
        block = src[src.index("function asEmailSetting("):]
        block = block[:block.index("\n}\n")]
        self.assertIn('if (inherited) {\n    return { sender: "", sender_name: "", app_password: "",', block)

    def test_health_counts_only_own_sender(self):
        src = _fn("org-settings")
        block = src[src.index("const hasConfiguredSender"):]
        block = block[:block.index("};")]
        self.assertNotIn("hasConfiguredSender(source", block)


class TenantRowOwnership(unittest.TestCase):
    def test_upsert_with_foreign_id_is_rejected(self):
        src = _fn("tenant-admin")
        for action, table, msg in (("upsert_project", "organization_projects", "Project not found"),
                                   ("upsert_team", "organization_teams", "Team not found")):
            block = src[src.index('if (action === "%s")' % action):]
            block = block[:block.index("return out({ ok: true")]
            guard = block.index("if (id && !before.id) return out({ error: \"%s in this organization.\" }, 404);" % msg)
            self.assertLess(guard, block.index('from("%s").upsert(' % table), action)


class JavaCommentInjection(unittest.TestCase):
    def test_comment_terminator_is_broken(self):
        import engine as E
        for title in ("a */ class P{} /*", "*/", "**/", "*/*/", "x */\n@Listeners(P.class)"):
            out = E._java_comment(title)
            self.assertNotIn("*/", out, title)
            self.assertNotIn("/*", out, title)
            self.assertNotIn("\n", out, title)

    def test_story_header_uses_comment_cleaner(self):
        import engine as E
        self.assertEqual(_read("engine.py").count('L.append("/** %s */" % _java_comment(story_name(story)))'), 1)
        for sid in ("12", "file-1"):            # a tracker story, and a file (its name can come from the sheet)
            java = E.generate_selfhealing_test_class({"id": sid, "title": "a */ class P{} /*"}, [], "p")[0]
            header = next(line for line in java.splitlines() if line.startswith("/**"))
            self.assertEqual((header.count("*/"), header.endswith(" */")), (1, True), header)


class JMeterFunctionInjection(unittest.TestCase):
    def test_function_calls_become_literal(self):
        from perf.targets.jmeter import _to_jm, _x
        self.assertEqual(_to_jm("${__groovy(1)}"), "\\${__groovy(1)}")
        self.assertEqual(_to_jm("a ${__javaScript(1)} b"), "a \\${__javaScript(1)} b")
        self.assertEqual(_to_jm("${x${__P(a)}}"), "\\${x\\${__P(a)}}")
        self.assertNotIn("${__", _x("${__BeanShell(x)}").replace("\\${", ""))

    def test_variables_stay_live(self):
        from perf.targets.jmeter import _to_jm
        self.assertEqual(_to_jm("https://{{host}}/api"), "https://${host}/api")
        self.assertEqual(_to_jm("user=${email}"), "user=${email}")


if __name__ == "__main__":
    unittest.main()
