"""Fingerprint unlock after the app sits idle: signing out on one device must
not delete the sessions of the user's other devices (GoTrue /logout defaults to
scope=global)."""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class SignOutScope(unittest.TestCase):
    def test_sign_out_only_ends_this_device_session(self):
        import auth_supabase as A
        calls = []

        class _Client:
            def post(self, url, **kw):
                calls.append(url)
                return mock.Mock(status_code=204)

        session = {"access_token": "a.b.c", "refresh_token": "r",
                   "expires_at": 9999999999, "user": {}}
        with mock.patch.object(A, "_client", return_value=_Client()), \
                mock.patch.object(A, "access_token", return_value="a.b.c"), \
                mock.patch.object(A, "_load_session", return_value=session), \
                mock.patch.object(A, "_save_session") as save:
            A.sign_out()
        logout = [u for u in calls if "/auth/v1/logout" in u]
        self.assertEqual(len(logout), 1)
        self.assertTrue(logout[0].endswith("/auth/v1/logout?scope=local"), logout[0])
        save.assert_called_once_with(None)

    def test_no_global_logout_anywhere(self):
        with open(os.path.join(ROOT, "auth_supabase.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn('/auth/v1/logout",', src)
        self.assertNotIn("scope=global", src)


if __name__ == "__main__":
    unittest.main()
