"""Drives the real sign-in card through every screen switch of the reset flow:
sign in -> code -> (resend / back) -> code -> Set your password -> app,
and sign in <-> sign up, on the desktop and the phone layout. Network calls
are faked at the auth_supabase boundary; everything else is the real UI code."""
import os
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import flet as ft  # noqa: E402

JWT = "aaa.bbb.ccc"


def _walk(c, seen=None):
    seen = seen if seen is not None else set()
    if c is None or id(c) in seen:
        return
    seen.add(id(c))
    yield c
    for attr in ("content", "controls", "title", "leading", "trailing", "actions"):
        try:
            v = getattr(c, attr, None)
        except Exception:
            v = None
        if isinstance(v, (list, tuple)):
            for x in v:
                yield from _walk(x, seen)
        elif isinstance(v, ft.Control):
            yield from _walk(v, seen)


def _texts(root):
    return [c.value for c in _walk(root) if isinstance(c, ft.Text) and isinstance(c.value, str)]


def _clickable(root, text):
    """The control whose on_click fires for a visible label."""
    for c in _walk(root):
        if getattr(c, "on_click", None) is None:
            continue
        if text in _texts(c):
            return c
    raise AssertionError(f"no clickable {text!r}; texts={_texts(root)}")


def _field(root, hint):
    for c in _walk(root):
        if isinstance(c, ft.TextField) and c.hint_text == hint:
            return c
    raise AssertionError(f"no field {hint!r}")


class FakeApp:
    def __init__(self, mobile=False):
        self.page = mock.MagicMock()
        self.page.width, self.page.height = ((400, 860) if mobile else (1280, 820))
        self.user = None
        self.ui_lang = "en"
        self.creds = {}
        self.active = "setup"
        self.view = None
        self.signed_out = 0

    # the main window's helpers the login card calls
    def ui_safe(self, fn, *a, **k):
        fn(*a, **k)

    def _bg(self, fn, *a, **k):
        fn(*a, **k)

    def render(self, *a, **k):
        import login
        if self.user and not self.user.get("must_reset"):
            self.view = "APP"
        else:
            self.view = login.login_gate(self)

    def _sign_out(self, *a, **k):
        self.signed_out += 1
        import auth_supabase
        auth_supabase._save_session(None)
        self.user = None
        self._auth_mode = "signin"
        self.render()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        # Methods of the real App that only have side effects here.
        if name in FakeApp.METHODS:
            m = mock.MagicMock(name=name)
            object.__setattr__(self, name, m)
            return m
        raise AttributeError(name)

    METHODS = {"_close_dialog", "_toast", "_switch_user_creds", "_show_mobile_release_notes",
               "_show_dialog", "_run_update_check", "_persist_theme", "_check_mobile_update",
               "_login_parallax"}

    def _entrance(self, ctl, *a, **k):
        self.entrances = getattr(self, "entrances", 0) + 1
        return ctl


class _Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._b = body or {}
        self.text = ""

    def json(self):
        return self._b


def _payload():
    return {"access_token": JWT, "refresh_token": "rt", "expires_at": int(time.time()) + 3600,
            "user": {"id": "u1", "email": "u1@example.com", "email_confirmed_at": "x",
                     "app_metadata": {"role": "Viewer", "must_reset": False}}}


class ResetCodeScreens(unittest.TestCase):
    MOBILE = False

    def setUp(self):
        import auth_supabase as A
        import strings
        strings.set_ui_lang("en")
        self.A = A
        A._session_data = None
        self.calls = []
        store = {"v": None}

        def _save(d):
            A._session_data = d
            store["v"] = d

        def _post(url, json=None, **k):
            self.calls.append((url.rsplit("/", 1)[-1], json))
            if url.endswith("/recover"):
                return _Resp(200, {})
            if url.endswith("/verify"):
                return _Resp(200, _payload()) if json["token"] == "123456" else _Resp(403, {"msg": "Token has expired or is invalid"})
            if url.endswith("set-password"):
                return _Resp(200, {"ok": True})
            if "grant_type=password" in url:
                # Supabase ends all sessions on a password change; the app
                # signs in again with the new password.
                ok = json.get("password") == "NewPassw0rd!x"
                return _Resp(200, _payload()) if ok else _Resp(400, {"msg": "Invalid login credentials"})
            return _Resp(404)

        def _get(url, **k):
            u = dict(_payload()["user"])
            return _Resp(200, u)
        client = mock.Mock(post=mock.Mock(side_effect=_post), get=mock.Mock(side_effect=_get))
        self.p = [mock.patch.object(A, "_save_session", side_effect=_save),
                  mock.patch.object(A, "_load_session", side_effect=lambda: A._session_data),
                  mock.patch.object(A, "configured", return_value=True),
                  mock.patch.object(A, "_client", return_value=client),
                  mock.patch.object(A, "access_token", return_value=JWT),
                  mock.patch("platform_caps.is_mobile", return_value=self.MOBILE)]
        for x in self.p:
            x.start()
        self.app = FakeApp(mobile=self.MOBILE)
        self.app._auth_email = "u1@example.com"
        self.app.render()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.A._session_data = None

    def click(self, label):
        _clickable(self.app.view, label).on_click(None)

    def test_full_reset_flow_and_switches(self):
        app = self.app
        self.assertIn("Welcome back", _texts(app.view))
        # sign in -> sign up -> sign in
        self.click("Create one")
        self.assertEqual(app._auth_mode, "signup")
        self.assertIn("Create your account", _texts(app.view))
        self.assertNotIn("Forgot password?", _texts(app.view))
        self.click("Sign in")
        self.assertEqual(app._auth_mode, "signin")
        self.assertIn("Welcome back", _texts(app.view))
        # Forgot password -> code screen
        self.click("Forgot password?")
        self.assertEqual(app._auth_mode, "code")
        self.assertEqual(self.calls[-1], ("recover", {"email": "u1@example.com"}))
        t = _texts(app.view)
        self.assertIn("Check your email", t)
        self.assertIn("Verify code", t)
        # back to sign in, then forgot again
        self.click("Back to sign in")
        self.assertEqual(app._auth_mode, "signin")
        self.assertIn("Welcome back", _texts(app.view))
        self.click("Create one")
        self.assertEqual(app._auth_mode, "signup")
        self.click("Sign in")
        self.click("Forgot password?")
        self.assertEqual(app._auth_mode, "code")
        # resend uses the same address
        n = len(self.calls)
        self.click("Send a new code")
        self.assertEqual(self.calls[n], ("recover", {"email": "u1@example.com"}))
        # bad format, then wrong code: stays on code screen with an error
        _field(app.view, "6-digit code").value = "12ab"
        self.click("Verify code")
        self.assertEqual(app._auth_mode, "code")
        self.assertIn("numbers only", app._auth_msg[1])
        _field(app.view, "6-digit code").value = "654321"
        self.click("Verify code")
        self.assertEqual(app._auth_mode, "code")
        self.assertIn("wrong or has expired", app._auth_msg[1])
        self.assertIsNone(app.user)
        # right code -> Set your password screen
        _field(app.view, "6-digit code").value = "123 456"
        self.click("Verify code")
        self.assertTrue(app.user and app.user["must_reset"])
        # The Set-your-password card fades in once, even when background work
        # redraws it right after the code is accepted.
        before = getattr(app, "entrances", 0)
        app.render()
        app.render()
        self.assertEqual(getattr(app, "entrances", 0), before)
        t = _texts(app.view)
        self.assertIn("Set your password", t)
        self.assertIn("Code accepted. Choose a new password for your account.", t)
        # a background revalidation must NOT unlock the app
        app.user = self.A.revalidate()
        app.render()
        self.assertNotEqual(app.view, "APP")
        # mismatch stays; matching strong password unlocks the app
        def pw_fields():
            f = [c for c in _walk(app.view) if isinstance(c, ft.TextField) and c.password]
            return f[-2], f[-1]
        newpw, conf = pw_fields()
        newpw.value, conf.value = "NewPassw0rd!x", "Different0!x"
        self.click(self._primary_label())
        self.assertNotEqual(app.view, "APP")
        self.assertIn("Set your password", _texts(app.view))
        newpw, conf = pw_fields()      # the card was rebuilt
        newpw.value = conf.value = "NewPassw0rd!x"
        self.click(self._primary_label())
        self.assertEqual(app.view, "APP", (getattr(app, "_auth_msg", None), app.user, self.calls[-3:]))
        self.assertFalse(self.A.recovery_pending())
        names = [c[0] for c in self.calls]
        i = names.index("set-password")
        self.assertEqual(self.calls[i][1], {"password": "NewPassw0rd!x"})
        # any sign-in after the password change uses the NEW password
        for name, body in self.calls[i + 1:]:
            if name.startswith("token?grant_type=password"):
                self.assertEqual(body["password"], "NewPassw0rd!x")

    def test_sign_out_from_new_password_screen(self):
        app = self.app
        self.click("Forgot password?")
        _field(app.view, "6-digit code").value = "123456"
        self.click("Verify code")
        self.assertIn("Set your password", _texts(app.view))
        self.click("Sign out")
        self.assertIsNone(app.user)
        self.assertFalse(self.A.recovery_pending())
        t = _texts(app.view)
        self.assertIn("Forgot password?", t)
        self.assertNotIn("Check your email", t)

    def _primary_label(self):
        import strings
        return strings.t("reset_submit")


class ResetCodeScreensMobile(ResetCodeScreens):
    MOBILE = True


if __name__ == "__main__":
    unittest.main()
