"""deploy/web: the sign-in gate and the user tool of the hosted web version."""
import http.client
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.parse import urlencode

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "deploy", "web"))
import gate    # noqa: E402
import users   # noqa: E402

PASSWORD = "correct horse battery"


class _Base(unittest.TestCase):
    def setUp(self):
        self.conf = tempfile.mkdtemp()
        p = mock.patch.object(users, "CONF", self.conf)
        p.start()
        self.addCleanup(p.stop)
        self.ran = []
        self.port_a = users.add("ahmed", PASSWORD, run=lambda *a: self.ran.append(a))
        self.port_b = users.add("sara", PASSWORD + "!", run=lambda *a: self.ran.append(a))
        self.now = 1_000_000.0
        self.gate = gate.Gate(os.path.join(self.conf, "users.json"), b"s" * 32,
                              clock=lambda: self.now)


class Users(_Base):
    def test_each_user_gets_their_own_port_and_service(self):
        self.assertNotEqual(self.port_a, self.port_b)
        self.assertEqual(self.ran, [("enable", "--now", "qastudio@ahmed"),
                                    ("enable", "--now", "qastudio@sara")])
        with open(os.path.join(self.conf, "sara.env")) as f:
            self.assertEqual(f.read(), "FLET_SERVER_PORT=%d\n" % self.port_b)

    def test_password_is_not_stored(self):
        with open(os.path.join(self.conf, "users.json")) as f:
            self.assertNotIn(PASSWORD, f.read())

    def test_bad_names_are_refused(self):
        for name in ("A", "../x", "a b", "x" * 30, "ahmed"):
            with self.assertRaises(SystemExit):
                users.add(name, PASSWORD, run=lambda *a: None)


class Sessions(_Base):
    def test_cookie_leads_to_that_users_port_only(self):
        name, record = self.gate.session_user(self.gate.issue("sara"))
        self.assertEqual((name, record["port"]), ("sara", self.port_b))

    def test_expired_tampered_and_removed_are_refused(self):
        token = self.gate.issue("ahmed")
        self.assertIsNone(self.gate.session_user(token[:-4] + "AAAA"))
        self.assertIsNone(self.gate.session_user("garbage"))
        self.now += gate.TTL + 1
        self.assertIsNone(self.gate.session_user(token))
        self.now -= gate.TTL + 1
        users.remove("ahmed", run=lambda *a: None)
        self.assertIsNone(self.gate.session_user(token))

    def test_new_password_signs_browsers_out(self):
        token = self.gate.issue("ahmed")
        users.passwd("ahmed", "another long password")
        self.assertIsNone(self.gate.session_user(token))

    def test_guessing_is_limited_then_allowed_again(self):
        for _ in range(gate.MAX_PER_IP):
            self.assertEqual(self.gate.check("ahmed", "nope", "1.2.3.4"), "bad")
        self.assertEqual(self.gate.check("ahmed", PASSWORD, "1.2.3.4"), "locked")
        self.assertEqual(self.gate.check("ahmed", PASSWORD, "5.6.7.8"), "ok")
        self.now += gate.WINDOW + 1
        self.assertEqual(self.gate.check("ahmed", PASSWORD, "1.2.3.4"), "ok")


class Http(_Base):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gate.make_handler(self.gate))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        conn.request(method, path, body, headers or {})
        res = conn.getresponse()
        res.read()
        conn.close()
        return res

    def sign_in(self, password=PASSWORD, **headers):
        return self.call("POST", "/auth/login", urlencode({"name": "Ahmed ", "password": password}),
                         headers)

    def test_no_cookie_goes_to_sign_in_and_gets_no_port(self):
        res = self.call("GET", "/auth/verify")
        self.assertEqual((res.status, res.getheader("Location")), (302, "/auth/login"))
        self.assertIsNone(res.getheader("X-Qa-Port"))

    def test_sign_in_then_verify(self):
        res = self.sign_in()
        cookie = res.getheader("Set-Cookie")
        self.assertEqual(res.status, 303)
        for flag in ("HttpOnly", "Secure", "SameSite=Lax"):
            self.assertIn(flag, cookie)
        head = {"Cookie": cookie.split(";")[0], "X-Forwarded-Host": "qa.example.org"}
        ok = self.call("GET", "/auth/verify", headers=head)
        self.assertEqual((ok.status, ok.getheader("X-Qa-Port")), (200, str(self.port_a)))
        same = dict(head, Origin="https://qa.example.org")
        self.assertEqual(self.call("GET", "/auth/verify", headers=same).status, 200)
        other = dict(head, Origin="https://evil.example.org")
        self.assertEqual(self.call("GET", "/auth/verify", headers=other).status, 403)

    def test_wrong_password_and_foreign_post(self):
        self.assertEqual(self.sign_in("wrong").status, 401)
        self.assertEqual(self.sign_in(Origin="https://evil.example.org").status, 403)


if __name__ == "__main__":
    unittest.main()
