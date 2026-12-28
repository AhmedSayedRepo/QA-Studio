#!/usr/bin/env python3
"""Sign-in gate in front of the hosted QA Studio instances.

Caddy asks GET /auth/verify before every request (forward_auth). A signed-in
browser gets 200 plus X-Qa-Port, the port of *that user's own* QA Studio
process; anyone else is sent to the sign-in page. A cookie is used rather than
HTTP basic auth because Safari doesn't send basic auth on the WebSocket the app
runs over. Standard library only.
"""
import base64
import hashlib
import hmac
import html
import json
import os
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

COOKIE = "qa_gate"
TTL = 30 * 24 * 3600
WINDOW = 15 * 60
MAX_PER_IP = 10
MAX_PER_NAME = 30
SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)   # ~16 MB per check


def hash_password(password, salt=None):
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **SCRYPT)
    return salt.hex(), digest.hex()


class Gate:
    def __init__(self, users_file, secret, clock=time.time):
        self.users_file, self.secret, self.clock = users_file, secret, clock
        self._fails = {}
        self._fail_lock = threading.Lock()
        self._hash_lock = threading.Lock()     # one scrypt at a time on 1 GB

    def users(self):
        try:
            with open(self.users_file, encoding="utf-8") as f:
                return json.load(f).get("users", {})
        except (OSError, ValueError):
            return {}                           # fail closed

    # ── sessions ────────────────────────────────────────────────────────────
    def _sign(self, name, expires, pw_hash):
        msg = ("%s|%d|%s" % (name, expires, pw_hash)).encode("utf-8")
        return hmac.new(self.secret, msg, hashlib.sha256).hexdigest()

    def issue(self, name):
        expires = int(self.clock()) + TTL
        sig = self._sign(name, expires, self.users()[name]["hash"])
        return base64.urlsafe_b64encode(
            ("%s|%d|%s" % (name, expires, sig)).encode("utf-8")).decode("ascii")

    def session_user(self, token):
        """(name, record) for a valid cookie, else None. Changing a password or
        removing a user ends their sessions."""
        try:
            name, expires, sig = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8").split("|")
            expires = int(expires)
        except (ValueError, UnicodeError):
            return None
        record = self.users().get(name)
        if not record or expires < self.clock():
            return None
        good = self._sign(name, expires, record["hash"])
        if not hmac.compare_digest(sig.encode("utf-8"), good.encode("ascii")):
            return None
        return name, record

    # ── sign-in with a limit on guessing ────────────────────────────────────
    def _recent(self, key):
        now = self.clock()
        hits = [t for t in self._fails.get(key, []) if now - t < WINDOW]
        if hits:
            self._fails[key] = hits
        else:
            self._fails.pop(key, None)
        return len(hits)

    def check(self, name, password, ip):
        """'ok', 'bad' or 'locked'."""
        keys = (("ip", ip), ("name", name[:64]))
        with self._fail_lock:
            if self._recent(keys[0]) >= MAX_PER_IP or self._recent(keys[1]) >= MAX_PER_NAME:
                return "locked"
            # Counted before the slow hash, so parallel guesses can't slip past.
            for key in keys:
                self._fails.setdefault(key, []).append(self.clock())
        record = self.users().get(name)
        salt = bytes.fromhex(record["salt"]) if record else b"\0" * 16
        with self._hash_lock:
            digest = hash_password(password, salt)[1]
        if not record or not hmac.compare_digest(digest, record["hash"]):
            return "bad"
        with self._fail_lock:
            self._fails.pop(keys[0], None)
            self._fails.pop(keys[1], None)
        return "ok"


PAGE = """<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>QA Studio</title>
<style>
body{font-family:system-ui,sans-serif;background:#0b1020;color:#e8ecf4;display:flex;
min-height:100vh;margin:0;align-items:center;justify-content:center}
form{width:min(320px,90vw);display:flex;flex-direction:column;gap:12px}
input,button{font-size:16px;padding:12px;border-radius:10px;border:1px solid #2b3552}
input{background:#131a30;color:inherit;direction:ltr}
button{background:#0891b2;color:#fff;border:0}
p{color:#f87171;margin:0;min-height:1.2em}
</style>
<form method="post" action="/auth/login">
<h2>QA Studio</h2>
<p>%s</p>
<input name="name" placeholder="اسم المستخدم" autocomplete="username" autocapitalize="none" required>
<input name="password" type="password" placeholder="الباسورد" autocomplete="current-password" required>
<button>دخول</button>
</form></html>"""


def make_handler(gate):
    class Handler(BaseHTTPRequestHandler):
        timeout = 15

        def log_message(self, *args):       # no request lines in the journal
            pass

        def _send(self, status, body="", headers=()):
            data = body.encode("utf-8")
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _host(self):
            return self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or ""

        def _foreign_origin(self):
            """Another site must not open the app's WebSocket with our cookie."""
            origin = self.headers.get("Origin")
            return bool(origin) and urlsplit(origin).netloc.lower() != self._host().lower()

        def _token(self):
            jar = SimpleCookie()
            try:
                jar.load(self.headers.get("Cookie", ""))
            except CookieError:
                return ""
            return jar[COOKIE].value if COOKIE in jar else ""

        def _cookie(self, value, max_age):
            return ("Set-Cookie", "%s=%s; Path=/; Max-Age=%d; HttpOnly; Secure; SameSite=Lax"
                    % (COOKIE, value, max_age))

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/auth/verify":
                if self._foreign_origin():
                    return self._send(403, "forbidden")
                session = gate.session_user(self._token())
                if session is None:
                    return self._send(302, "", [("Location", "/auth/login")])
                return self._send(200, "", [("X-Qa-Port", str(int(session[1]["port"])))])
            if path == "/auth/login":
                return self._send(200, PAGE % "")
            if path == "/auth/logout":
                return self._send(303, "", [("Location", "/auth/login"), self._cookie("", 0)])
            return self._send(404, "not found")

        do_HEAD = do_GET

        def do_POST(self):
            if urlsplit(self.path).path != "/auth/login" or self._foreign_origin():
                return self._send(403, "forbidden")
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if not 0 < length <= 4096:
                return self._send(413, "too large")
            form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            name = (form.get("name", [""])[0]).strip().lower()
            password = form.get("password", [""])[0]
            # Caddy appends the real client address last.
            ip = self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[-1].strip()
            result = gate.check(name, password, ip)
            if result == "locked":
                return self._send(429, PAGE % "محاولات كتير. استنى ربع ساعة.")
            if result == "bad":
                return self._send(401, PAGE % html.escape("الاسم أو الباسورد غلط."))
            return self._send(303, "", [("Location", "/"), self._cookie(gate.issue(name), TTL)])

    return Handler


def main():
    users_file = os.environ.get("QA_GATE_USERS", "/etc/qastudio/users.json")
    secret_file = os.environ.get("QA_GATE_SECRET_FILE", "/etc/qastudio/secret")
    with open(secret_file, "rb") as f:
        secret = f.read().strip()
    if len(secret) < 32:
        raise SystemExit("the gate secret is missing or too short")
    port = int(os.environ.get("QA_GATE_PORT", "8500"))
    ThreadingHTTPServer(("127.0.0.1", port), make_handler(Gate(users_file, secret))).serve_forever()


if __name__ == "__main__":
    main()
