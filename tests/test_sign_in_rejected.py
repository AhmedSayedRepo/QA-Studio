"""A sign-in that the server turns away leaves a trace, and says what to do."""
import email.utils
import json
import time
import unittest
from unittest import mock

import requests

import auth_supabase as auth
import strings

EMAIL, PASSWORD = "someone+qa@example.com", 'Pa"ss wörd/1'
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVl"


def reply(status, body="", **headers):
    r = requests.Response()
    r.status_code = status
    r._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    r.encoding = "utf-8"
    r.headers.update({k.replace("_", "-"): v for k, v in headers.items()})
    return r


class Rejected(unittest.TestCase):
    def setUp(self):
        self.lang = strings.UI_LANG
        strings.set_ui_lang("en")
        self.addCleanup(strings.set_ui_lang, self.lang)

    def sign_in(self, r):
        self.logged = []
        client = mock.Mock()
        client.post.return_value = r
        with mock.patch.object(auth, "_client", return_value=client), \
                mock.patch.object(auth._diag, "log_warn", lambda *a: self.logged.append(" ".join(a))):
            ok, msg, user = auth.sign_in(f" {EMAIL} ", PASSWORD)
        self.posts = client.post.call_count
        self.assertFalse(ok)
        self.assertIsNone(user)
        return msg

    def test_the_log_says_who_answered_and_how(self):
        self.sign_in(reply(429, "error code: 1015", Server="cloudflare", CF_RAY="8abc-CAI",
                           Retry_After="30", sb_request_id="req-1", X_Other="no", Set_Cookie="__cf_bm=secret"))
        line, = self.logged
        for part in ("status=429", "server=cloudflare", "cf-ray=8abc-CAI", "retry-after=30",
                     "sb-request-id=req-1", "error code: 1015"):
            self.assertIn(part, line)
        self.assertNotIn("x-other", line.lower())
        self.assertNotIn("secret", line)

    def test_no_email_password_or_token_in_the_log(self):
        from urllib.parse import quote, quote_plus
        body = " ".join([EMAIL, EMAIL.upper(), quote(EMAIL), quote_plus(EMAIL), "other@example.org", PASSWORD,
                         json.dumps(PASSWORD), json.dumps(PASSWORD, ensure_ascii=False), quote(PASSWORD),
                         quote_plus(PASSWORD), JWT, auth.SUPABASE_ANON_KEY, '"refresh_token":"abc123xyz"'])
        for r in (reply(400, body), reply(400, "ok", sb_echo=body), reply(400, "x" * 290 + " " + body)):
            self.sign_in(r)
            line, = self.logged
            for secret in ("someone", "SOMEONE", "example", "Pa", "rd/1", "rd%2F1", "eyJ", "sb_publishable", "abc123"):
                self.assertNotIn(secret, line)

    def test_the_log_is_one_short_line(self):
        self.sign_in(reply(403, "<html>\r\n" + "word\n" * 500))
        self.assertNotIn("\n", self.logged[0])
        self.assertLess(len(self.logged[0]), 600)

    def test_too_many_requests_is_said_plainly_and_not_retried(self):
        for body in ("", {"msg": "Request rate limit reached"}):
            msg = self.sign_in(reply(429, body))
            self.assertEqual(msg, strings.t("login_err_wait"))
            self.assertEqual(self.posts, 1)

    def test_the_wait_is_given_when_the_server_gives_it(self):
        self.assertIn("30 seconds", self.sign_in(reply(429, Retry_After="30")))
        self.assertIn("5 minutes", self.sign_in(reply(429, Retry_After="270")))
        date = email.utils.formatdate(time.time() + 600, usegmt=True)
        self.assertIn("10 minutes", self.sign_in(reply(429, Retry_After=date)))
        for odd in ("0", "-5", "soon", "²", "Wed, 21 Oct 2015 07:28:00 GMT", "9" * 400):
            self.assertEqual(self.sign_in(reply(429, Retry_After=odd)), strings.t("login_err_wait"))

    def test_every_language(self):
        for key in ("login_err_wait", "login_err_wait_seconds", "login_err_wait_minutes"):
            texts = {lang: strings._STRINGS[lang][key] for lang in ("en", "ar", "fr", "tr", "es", "de", "nl")}
            self.assertEqual(len(set(texts.values())), 7)
            for text in texts.values():
                self.assertEqual("{n}" in text, key != "login_err_wait")
        strings.set_ui_lang("ar")
        self.assertIn("30", self.sign_in(reply(429, Retry_After="30")))

    def test_other_answers_read_as_before(self):
        self.assertEqual(self.sign_in(reply(400, {"msg": "Invalid login credentials"})), "Incorrect email or password.")
        self.assertEqual(self.sign_in(reply(500)), "Request failed (500).")


if __name__ == "__main__":
    unittest.main()
