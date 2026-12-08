"""Team delete (with reassignment) and the expandable organization rows."""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class EdgeFunction(unittest.TestCase):
    def test_delete_team_moves_members_before_deleting(self):
        src = _read("supabase", "functions", "tenant-admin", "index.ts")
        block = src[src.index('if (action === "delete_team")'):]
        block = block[:block.index('if (["suspend"')]
        self.assertIn("team.org_id !== orgId", block)
        self.assertIn("target.org_id !== orgId", block)
        self.assertLess(block.index('from("team_memberships").insert(rows)'),
                        block.index('from("team_memberships").delete().eq("team_id", teamId)'))
        self.assertLess(block.index('from("team_memberships").delete().eq("team_id", teamId)'),
                        block.index('from("organization_teams").delete()'))
        self.assertIn('"team.deleted"', block)


class OrgsScreen(unittest.TestCase):
    def test_delete_and_people_wiring(self):
        src = _read("orgs_screen.py")
        self.assertIn('_tenant_save("delete_team", team_id=team_id, reassign_to=reassign_to or ""', src)
        self.assertIn('on_click=lambda e, t=dict(team), d=data: _delete_team(t, d)', src)
        self.assertIn('if action in ("upsert_project", "upsert_team", "delete_team"):', src)
        self.assertIn("_load_people(app, force=True)", src)

    def test_load_people_and_role_labels(self):
        sys.modules.setdefault("flet", mock.MagicMock())
        import orgs_screen as O
        app = mock.MagicMock()
        for k in ("_orgs_people", "_orgs_people_loading", "_orgs_people_at", "_orgs_expanded",
                  "_orgs_list", "_orgs_loading"):
            if hasattr(app, k):
                delattr(app, k)
        app.active = "users"
        rows = [{"id": "1", "email": "a@x", "org_id": "4", "role": "Admin"}]
        with mock.patch.object(O.auth, "admin_list_users", return_value=(True, rows)), \
                mock.patch.object(O.threading, "Thread") as T:
            T.side_effect = lambda target, daemon: mock.MagicMock(start=target)
            O._load_people(app)
        self.assertEqual(app._orgs_people, rows)
        self.assertFalse(app._orgs_people_loading)
        self.assertEqual(O._role_label("Admin"), O.strings.t("role_superadmin"))
        self.assertEqual(O._role_label("OrgManager"), O.strings.t("role_orgmanager"))
        self.assertEqual(O._role_label("Custom"), "Custom")


if __name__ == "__main__":
    unittest.main()
