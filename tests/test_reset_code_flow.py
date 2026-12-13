"""Forgot password with a typed code: the "Reset password" email carries a
numeric code (Supabase recovery OTP); a valid code signs the user in and keeps
them in the Set-your-password gate until the new password is saved."""
import os
import re
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

LANGS = ("en", "ar", "fr", "tr", "es", "de", "nl")
JWT = "aaa.bbb.ccc"


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class _Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body or {}
        self.text = ""

    def json(self):
        return self._body


def _payload(uid="u1", must_reset=False):
    return {"access_token": JWT, "refresh_token": "rt-" + uid,
            "expires_at": int(time.time()) + 3600,
            "user": {"id": uid, "email": uid + "@example.com",
                     "app_metadata": {"role": "Viewer", "must_reset": must_reset}}}


class ResetCodeAuth(unittest.TestCase):
    def setUp(self):
        import auth_supabase as A
        self.A = A
        self.saved = {"v": None}
        A._session_data = None

        def _save(data):
            A._session_data = data
            self.saved["v"] = data

        def _load():
            return A._session_data
        self.patches = [
            mock.patch.object(A, "_save_session", side_effect=_save),
            mock.patch.object(A, "_load_session", side_effect=_load),
            mock.patch.object(A, "configured", return_value=True),
        ]
        for p in self.patches:
            p.start()
        self.client = mock.Mock()
        self.patches.append(mock.patch.object(A, "_client", return_value=self.client))
        self.patches[-1].start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.A._session_data = None

    def test_bad_format_never_calls_server(self):
        for code in ("", "12ab56", "123", "12345678901"):
            ok, reason, user = self.A.verify_recovery_code("u1@example.com", code)
            self.assertEqual((ok, reason, user), (False, "format", None), code)
        self.client.post.assert_not_called()

    def test_wrong_code_is_invalid(self):
        self.client.post.return_value = _Resp(403, {"error_code": "otp_expired"})
        ok, reason, user = self.A.verify_recovery_code("u1@example.com", "123456")
        self.assertEqual((ok, reason, user), (False, "invalid", None))
        self.assertIsNone(self.saved["v"])

    def test_valid_code_opens_reset_gate(self):
        self.client.post.return_value = _Resp(200, _payload())
        ok, reason, user = self.A.verify_recovery_code(" u1@example.com ", "12 34 56")
        self.assertTrue(ok)
        url = self.client.post.call_args[0][0]
        body = self.client.post.call_args[1]["json"]
        self.assertTrue(url.endswith("/auth/v1/verify"))
        self.assertEqual(body, {"type": "recovery", "email": "u1@example.com", "token": "123456"})
        self.assertTrue(user["must_reset"])
        self.assertTrue(self.A.recovery_pending())
        self.assertTrue(self.A.current_user()["must_reset"])

    def test_flag_survives_refresh_and_revalidate(self):
        self.client.post.return_value = _Resp(200, _payload())
        self.A.verify_recovery_code("u1@example.com", "123456")
        # token refresh (same user) keeps the gate
        self.assertTrue(self.A._store_session(_payload())["must_reset"])
        # server revalidation (must_reset false server-side) keeps the gate
        self.client.get.return_value = _Resp(200, _payload()["user"])
        with mock.patch.object(self.A, "access_token", return_value=JWT):
            self.assertTrue(self.A.revalidate()["must_reset"])

    def test_password_sign_in_and_other_user_clear_flag(self):
        self.client.post.return_value = _Resp(200, _payload())
        self.A.verify_recovery_code("u1@example.com", "123456")
        self.assertFalse(self.A._store_session(_payload("u2"))["must_reset"])
        self.A.verify_recovery_code("u1@example.com", "123456")
        self.assertFalse(self.A._store_session(_payload(), recovery_pending=False)["must_reset"])
        self.assertFalse(self.A.recovery_pending())

    def test_saving_new_password_clears_flag(self):
        self.client.post.return_value = _Resp(200, _payload())
        self.A.verify_recovery_code("u1@example.com", "123456")
        self.client.post.return_value = _Resp(200, {"ok": True})
        with mock.patch.object(self.A, "access_token", return_value=JWT):
            ok, _ = self.A.change_own_password("NewPassw0rd!x")
        self.assertTrue(ok)
        self.assertFalse(self.A.recovery_pending())
        self.assertFalse(self.A.current_user()["must_reset"])

    def test_failed_password_save_keeps_flag(self):
        self.client.post.return_value = _Resp(200, _payload())
        self.A.verify_recovery_code("u1@example.com", "123456")
        self.client.post.return_value = _Resp(400, {"error": "weak"})
        with mock.patch.object(self.A, "access_token", return_value=JWT):
            ok, _ = self.A.change_own_password("NewPassw0rd!x")
        self.assertFalse(ok)
        self.assertTrue(self.A.recovery_pending())


class ResetCodeScreen(unittest.TestCase):
    def test_strings_in_all_languages(self):
        import strings
        keys = ("login_code_title", "login_code_sub", "login_code_label", "login_code_hint",
                "login_code_verify", "login_code_resend", "login_code_back", "login_code_sent",
                "login_code_bad_format", "login_code_invalid", "login_code_wait",
                "reset_sub_recovery")
        for lang in LANGS:
            for k in keys:
                self.assertTrue(strings._STRINGS[lang].get(k), (lang, k))
            self.assertIn("{email}", strings._STRINGS[lang]["login_code_sub"], lang)

    def test_login_wires_code_step(self):
        src = _read("login.py")
        # Forgot password success switches the card to the code step.
        self.assertRegex(src, r'if ok:\s+app\._auth_mode = "code"')
        # A valid code goes through the same sign-in finish as a password.
        self.assertIn("auth.verify_recovery_code(em, code)", src)
        self.assertIn("_finish_sign_in(user)", src)
        self.assertIn("_finish_sign_in(user, email_tf.value, pwd_tf.value)", src)
        # Code step offers resend and a way back to sign in.
        self.assertIn('_link(strings.t("login_code_resend"), _forgot)', src)
        self.assertIn('_link(strings.t("login_code_back"), _back_to_signin)', src)
        # A reset-code session is never remembered with a password.
        self.assertIn("if save_pw and getattr(app, \"_login_remember\", True)", src)


class AccountEmailDesign(unittest.TestCase):
    def test_credentials_email_is_branded_and_escaped(self):
        import auth_email
        h = auth_email.credentials_email_html("Hi <b>", "l1", "l2", "Email", "a@b.co",
                                              "Temporary password", "P<w>&1", "l3")
        self.assertIn("cid:qastudio-logo", h)
        self.assertIn(auth_email.PURPLE, h)
        self.assertIn("Hi &lt;b&gt;", h)
        self.assertIn("P&lt;w&gt;&amp;1", h)
        self.assertNotIn("<b>", h)
        # Single-quoted attributes must not contain single-quoted font names.
        self.assertNotRegex(h, r"font-family:'")

    def test_rtl_variant(self):
        import auth_email
        h = auth_email.credentials_email_html("h", "a", "b", "e", "a@b.co", "p", "x", "c", rtl=True)
        self.assertIn("dir='rtl'", h)

    def test_users_screen_uses_shared_design(self):
        src = _read("users_screen.py")
        self.assertIn("auth_email.credentials_email_html(", src)
        self.assertNotIn("#1b1f3a", src)


if __name__ == "__main__":
    unittest.main()
