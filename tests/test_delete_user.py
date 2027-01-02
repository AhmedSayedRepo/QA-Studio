"""Users screen: delete an account for good, next to Revoke access."""
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import flet as ft
import audit_screen
import auth_supabase as auth
import main  # noqa: F401  (users_screen imports its helpers from it)
import strings
import users_screen


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _walk(c, seen=None):
    seen = set() if seen is None else seen
    if c is None or id(c) in seen or not isinstance(c, ft.Control):
        return
    seen.add(id(c))
    yield c
    for name in ("content", "controls", "actions", "title"):
        v = getattr(c, name, None)
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            yield from _walk(x, seen)


def _app(me, users):
    app = types.SimpleNamespace(
        user=me, active="users", creds={}, dialogs=[], toasts=[], errors=[],
        _users_list=users, _users_list_uid=me["id"], _orgs_list=[{"id": "o1", "name": "Org"}])
    app.shell = lambda title, sub, body, *a, **k: body
    app.ui_safe = lambda fn, *a: fn()
    app.render = lambda *a, **k: None
    app._show_dialog = app.dialogs.append
    app._close_dialog = lambda: None
    app._toast = lambda m, *a, **k: app.toasts.append(m)
    app._err = lambda m, *a, **k: app.errors.append(m)
    app._confirm = lambda *a, **k: None
    return app


ME = {"id": "me", "email": "me@example.com", "role": "SuperAdmin", "org_id": "o1"}
OTHER = {"id": "u2", "email": "two@example.com", "role": "Member", "org_id": "o1"}
BOSS = {"id": "u3", "email": "boss@example.com", "role": "SuperAdmin", "org_id": "o1"}


class Screen(unittest.TestCase):
    def _buttons(self, app):
        with mock.patch("orgs_screen._load"):
            body = users_screen.screen(app)
        return [c for c in _walk(body) if isinstance(c, ft.Container)
                and isinstance(c.content, ft.Icon) and c.content.icon == ft.Icons.DELETE_OUTLINE]

    def test_button_is_off_for_yourself_only(self):
        rows = self._buttons(_app(ME, [ME, OTHER, BOSS]))
        self.assertEqual([bool(b.on_click) for b in rows], [False, True, True])

    def test_org_manager_cannot_delete_a_super_admin(self):
        rows = self._buttons(_app(dict(ME, role="OrgManager"), [OTHER, BOSS]))
        self.assertEqual([bool(b.on_click) for b in rows], [True, False])

    def test_nothing_is_deleted_before_the_dialog_is_confirmed(self):
        app = _app(ME, [OTHER])
        btn = self._buttons(app)[0]

        class Now:
            def __init__(self, target, **k): self.target = target
            def start(self): self.target()
        with mock.patch.object(auth, "admin_delete_user", return_value=(True, "done")) as rm, \
                mock.patch.object(auth, "admin_list_users", return_value=(True, [])), \
                mock.patch.object(users_screen.threading, "Thread", Now):
            btn.on_click(None)
            rm.assert_not_called()
            dlg = app.dialogs[0]
            self.assertTrue(dlg.modal)
            self.assertIn("two@example.com", dlg.content.content.value)
            dlg.actions[0].on_click(None)          # Cancel
            rm.assert_not_called()
            yes = next(c for c in _walk(dlg.actions[1]) if isinstance(c, ft.FilledButton))
            yes.on_click(None)                     # Delete user
            rm.assert_called_once_with("u2")
        self.assertEqual(app._users_list, [])
        self.assertEqual(app.toasts, ["done"])


class Client(unittest.TestCase):
    def _post(self, resp):
        with mock.patch.object(auth, "configured", return_value=True), \
                mock.patch.object(auth, "access_token", return_value="t"), \
                mock.patch.object(auth, "_client") as c:
            c.return_value.post.return_value = resp
            out = auth.admin_delete_user("u2")
            self.assertEqual(c.return_value.post.call_args.kwargs["json"], {"delete_user_id": "u2"})
            return out

    def test_deleted(self):
        self.assertTrue(self._post(_Resp(200, {"ok": True, "deleted": "u2"}))[0])

    def test_older_server_is_not_reported_as_deleted(self):
        for resp in (_Resp(400, {"error": "Provide user_id or invite_email."}), _Resp(200, {"ok": True})):
            self.assertEqual(self._post(resp), (False, strings.t("users_delete_not_ready")))

    def _revalidate(self, resp):
        cached = {"user": {"id": "u2", "email": "two@example.com",
                           "app_metadata": {"role": "SuperAdmin", "org_id": "o1"}}}
        with mock.patch.object(auth, "configured", return_value=True), \
                mock.patch.object(auth, "access_token", return_value="t"), \
                mock.patch.object(auth, "_load_session", return_value=cached), \
                mock.patch.object(auth, "_client") as c:
            c.return_value.get.return_value = resp
            return auth.revalidate()

    def test_signed_in_user_is_locked_once_deleted(self):
        fresh = self._revalidate(_Resp(403, {"code": 403, "error_code": "user_not_found"}))
        self.assertEqual(fresh["id"], "u2")
        self.assertEqual(auth.caps_for(fresh), set())
        self.assertIsNone(self._revalidate(_Resp(403, {"error_code": "bad_jwt"})))
        self.assertIsNone(self._revalidate(_Resp(500, {})))


class Texts(unittest.TestCase):
    def test_every_language(self):
        for lang, table in strings._STRINGS.items():
            for key in ("users_delete_title", "users_delete_msg", "users_delete_yes", "users_deleted",
                        "users_delete_not_ready", "users_tip_delete_self", "users_tip_delete_super",
                        "audit_action_user_deleted", "upd_note_delete_user"):
                self.assertTrue(table.get(key), (lang, key))
            self.assertIn("{email}", table["users_delete_msg"])

    def test_audit_still_names_a_deleted_user(self):
        item = {"action": "user.deleted", "target_email": "",
                "details": {"target_email": "two@example.com", "actor_email": "me@example.com"}}
        self.assertIn("two@example.com", audit_screen._summary(item))
        self.assertEqual(audit_screen._person(item, "actor"), "me@example.com")


if __name__ == "__main__":
    unittest.main()
