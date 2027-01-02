"""The verification code after the password: a small site with two-factor sign-in
in a real Chrome, and what the page script takes for a code field."""
import http.server
import json
import os
import random
import shutil
import sys
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import engine as E  # noqa: E402
import sign_in_code as C  # noqa: E402
import site_explorer as X  # noqa: E402
import tests.test_sign_in_mail as Mail  # noqa: E402
from tests.real_home import real_home  # noqa: E402

SECRET = "JBSWY3DPEHPK3PXP"
CHROME = any(shutil.which(n) for n in ("google-chrome", "chromium", "chrome")) or os.name == "nt"
PAGE = "<!doctype html><meta charset=utf-8><title>%s</title><body>%s"
LOGIN = '<h1>Sign in</h1><form method=post action=/%s/login><input name=username><input type=password name=password>%s<button type=submit>Sign in</button></form>'
CODE = ('<h1>Two-factor authentication</h1><p>%s</p>%s<form method=post action=/%s/code><label>Code <input name=code autofocus></label>'
        '<button type=button>Cancel</button><button>Verify</button></form>')
BOXES = ('<h1>Enter the 6-digit code</h1><form method=post action=/boxes/code id=f><input type=hidden name=code id=all>%s</form><script>'
         'const b=[...document.querySelectorAll("[maxlength]")];b.forEach((e,i)=>e.oninput=()=>{if(b[i+1])b[i+1].focus();'
         'const v=b.map(x=>x.value).join("");if(v.length===6){all.value=v;f.submit()}})</script>' % ("<input maxlength=1 inputmode=numeric>" * 6))
DIALOG = ('<h1>Sign in</h1><input name=username><input type=password name=password><button type=submit onclick="d.hidden=false">Sign in</button>'
          '<div id=d hidden><p>Open your authenticator</p><input autocomplete=one-time-code id=c><button onclick="fetch(\'/dialog/code\','
          '{method:\'POST\',body:\'code=\'+c.value}).then(r=>{if(r.url.endsWith(\'/app\'))location=r.url})">Confirm</button></div>')


class Site(http.server.BaseHTTPRequestHandler):
    """/<way>/login. Ways: page, once (each code works once), boxes, beside, dialog, email, sms, plain."""
    used, tries, deliver, sent = set(), [], None, ""

    def log_message(self, *a):
        pass

    def send(self, body, title="Demo"):
        raw = (PAGE % (title, body)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def go(self, where, cookie=""):
        self.send_response(303)
        self.send_header("Location", where)
        if cookie:
            self.send_header("Set-Cookie", "sid=%s; Path=/" % cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def code_page(self, way, problem=""):
        said = {"email": "We sent a code to your email a***@b.com.", "sms": "We sent a code to your phone ending in 12."}.get(
            way, "Open your authenticator app.")
        self.send(BOXES if way == "boxes" else CODE % (said, problem, way))

    def do_GET(self):
        way, _, page = self.path.strip("/").partition("/")
        inside = "sid=in" in (self.headers.get("Cookie") or "")
        if page == "login":
            self.send(DIALOG if way == "dialog" else LOGIN % (way, "<label>Authenticator code <input name=code></label>" if way == "beside" else ""))
        elif page == "code":
            self.code_page(way)
        elif inside:
            self.send("<h1>%s</h1><nav><a href=/%s/app>Home</a> <a href=/%s/orders>Orders</a></nav>"
                      % ("Orders" if page == "orders" else "Welcome back", way, way))
        else:
            self.go("/%s/login" % way)

    def do_POST(self):
        way, _, page = self.path.strip("/").partition("/")
        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
        code = (form.get("code") or [""])[0]
        if page == "login" and way != "beside":
            good = form.get("password") == ["pw"]
            if good and way == "email" and Site.deliver:
                Site.sent = "%06d" % random.randrange(10 ** 6)
                threading.Timer(1, Site.deliver, ("Your code", "Order 555555 is waiting. Your sign-in code: %s" % Site.sent)).start()
            return self.go("/%s/%s" % (way, ("app" if way == "plain" else "code") if good else "login"), "in" if way == "plain" and good else "")
        self.tries.append((way, code))
        if code == {"email": Site.sent, "sms": "424242"}.get(way, E._totp(SECRET)) and not (way == "once" and code in self.used):
            self.used.add(code)
            return self.go("/%s/app" % way, "in")
        self.go("/beside/login") if way == "beside" else self.code_page(way, "<p>Wrong code, try again</p>")


class Secret(unittest.TestCase):
    def test_what_was_pasted(self):
        for text, want in (("jbsw y3dp ehpk 3pxp", SECRET), ("JBSWY3DPEHPK3PXP====", SECRET), ("123456", ""), ("", ""), ("not a secret!", ""),
                           ("otpauth://totp/Shop:a%40b.com?secret=JBSWY3DPEHPK3PXP&issuer=Shop", SECRET)):
            self.assertEqual(C.clean_secret(text), want, text)

    def test_a_case_that_types_the_code_itself_signs_in_as_written(self):
        import automation_targets as A
        case = {"explicit_login_flow": True, "intents": [{"role": "action", "verb": "type", "target": "Password", "value": "x"},
                                                         {"role": "action", "verb": "type", "target": "Code", "value": "{{OTP}}"}]}
        self.assertTrue(E._login_steps_as_authored(case, E._is_login_flow_action))
        self.assertTrue(A._login_steps_as_authored(case))
        case["intents"].pop()
        self.assertFalse(E._login_steps_as_authored(case, E._is_login_flow_action))
        self.assertFalse(A._login_steps_as_authored(case))


@unittest.skipUnless(shutil.which("node"), "Node isn't installed")
class NoCodeFilledIn(unittest.TestCase):
    """A generated project whose .env has no source for the code that the site asks for."""
    def sign_in(self, *pages):
        import automation_targets as A
        import subprocess
        import tempfile
        run = """
const pages = %s, page = { url: () => '', goto: async () => {}, waitForLoadState: async () => {},
  evaluate: async () => pages.length > 1 ? pages.shift() : pages[0] };
page.locator = () => ({ first: () => page.locator(), fill: async () => {}, click: async () => {}, count: async () => 1,
  waitFor: async () => {}, isVisible: async () => true });
const t = Date.now();
require('./auth').performLogin(page).then(() => '', (e) => e.message)
  .then((said) => console.log(JSON.stringify([said, Date.now() - t])));""" % json.dumps(pages)
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("auth.js", A._with_batch2_js(A._PW_AUTH_JS)), ("code-mail.js", ""), ("run.js", run),
                               (os.path.join("node_modules", "dotenv", "index.js"), "exports.config=()=>{};")):
                os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write(text)
            env = {k: v for k, v in os.environ.items() if k != "OTP_SECRET" and k not in C.ENV}
            env.update(APP_USER="demo", APP_PASS="pw")
            got = subprocess.run(["node", "run.js"], cwd=d, capture_output=True, encoding="utf-8", timeout=60, env=env)
        self.assertEqual(got.returncode, 0, got.stderr)
        return json.loads(got.stdout.splitlines()[-1])

    def test_it_says_what_to_fill_in(self):
        before = {"n": 0, "ask": False, "password": True, "sent": "", "ready": True}
        for sent, name in (("sms", "CODE_SMS"), ("email", "CODE_MAIL_USER"), ("", "OTP_SECRET")):
            said, _ = self.sign_in(before, {"n": 1, "ask": True, "password": False, "sent": sent, "ready": True})
            self.assertIn("Fill in", said)
            self.assertIn(name, said)

    def test_a_site_without_codes_is_hardly_slowed_down(self):
        said, ms = self.sign_in({"n": 0, "ask": False, "password": False, "sent": "", "ready": True})
        self.assertEqual(said, "")
        self.assertLess(ms, 2500)


class RealHome(unittest.TestCase):
    def test_a_browser_gets_the_real_home_and_the_tests_do_not(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": "empty", "QA_REAL_USERPROFILE": "mine"}):
            with real_home():
                self.assertEqual(os.environ["USERPROFILE"], "mine")
            self.assertEqual(os.environ["USERPROFILE"], "empty")

    @unittest.skipUnless("PYTEST_CURRENT_TEST" in os.environ, "conftest.py is pytest's")
    def test_the_real_home_is_kept(self):
        kept = [n for n in ("USERPROFILE", "HOME") if "QA_REAL_" + n in os.environ]
        self.assertTrue(kept)
        for name in kept:
            self.assertNotEqual(os.environ["QA_REAL_" + name], os.environ[name])


@unittest.skipUnless(CHROME, "Chrome not installed")
class RealBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        opts = webdriver.ChromeOptions()
        for arg in ("--headless=new", "--no-sandbox", "--disable-dev-shm-usage"):
            opts.add_argument(arg)
        # For the whole class: explore() starts a second Chrome of its own.
        home = real_home()
        home.__enter__()
        cls.addClassCleanup(home.__exit__, None, None, None)
        try:
            cls.driver = webdriver.Chrome(options=opts)
        except Exception as exc:
            cls.srv.shutdown()
            raise unittest.SkipTest("Chrome can't start here: %s" % type(exc).__name__)

    @classmethod
    def tearDownClass(cls):
        cls.driver.quit()
        cls.srv.shutdown()

    def setUp(self):
        Site.used.clear()
        Site.tries.clear()
        C._last.clear()
        C._once.clear()
        Site.deliver = None

    def explore(self, way, secret=SECRET, password="pw", **more):
        with mock.patch.dict(os.environ, {"OTP_SECRET": "", **{k: "" for k in C.ENV}}):
            return X.explore("%s/%s/app" % (self.base, way), {"url": "%s/%s/login" % (self.base, way), "user": "demo", "password": password,
                                                              "otp_secret": secret, **more}, limit=5)

    @unittest.skipUnless("QA_REAL_HOME" in os.environ or "QA_REAL_USERPROFILE" in os.environ, "conftest.py is pytest's")
    def test_the_apps_own_browser_gets_the_real_home_too(self):
        with mock.patch.object(X, "explore", lambda *a, **k: dict(os.environ)):
            seen = self.explore("page")
        for name in ("USERPROFILE", "HOME"):
            if "QA_REAL_" + name in os.environ:
                self.assertEqual(seen[name], os.environ["QA_REAL_" + name])

    def test_a_code_by_email(self):
        inbox = Mail.server(Mail.mail("Old", "Your sign-in code: 111111"))
        Site.deliver = lambda *what: inbox.mails.append(Mail.mail(*what))
        box = {"mail_user": "qa@example.com", "mail_pass": "app pw", "mail_host": inbox.place}
        self.assertEqual([p["headings"] for p in self.explore("email", **box)["pages"]], [["Welcome back"], ["Orders"]])
        self.assertEqual(Site.tries, [("email", Site.sent)])
        for why, more in (("code_mailbox", dict(box, mail_pass="secret-pw")), ("code_nomail", box)):
            Site.deliver = None
            with self.subTest(why), mock.patch.object(Mail.M.Mailbox.code, "__defaults__", (0, None, 1, time.sleep)):
                with self.assertRaises(X.CannotExplore) as got:
                    self.explore("email", **more)
                self.assertEqual(got.exception.why, why)
                self.assertNotIn("secret-pw", str(got.exception))
        # A mailbox that can't be read doesn't matter when no code comes by email.
        self.assertTrue(self.explore("page", **dict(box, mail_pass="secret-pw"))["pages"])
        inbox.shutdown()

    def test_the_fixed_sms_code(self):
        self.assertEqual([p["headings"] for p in self.explore("sms", sms_code="424242")["pages"]], [["Welcome back"], ["Orders"]])
        with self.assertRaises(X.CannotExplore) as got:
            self.explore("sms", sms_code="000000")
        self.assertEqual((got.exception.why, len(Site.tries)), ("code_refused", 2))

    def test_it_reads_the_pages_behind_the_code(self):
        for way in ("page", "boxes", "beside", "dialog", "plain"):
            with self.subTest(way):
                seen = [p["headings"] for p in self.explore(way)["pages"]]
                self.assertEqual(seen, [["Welcome back"], ["Orders"]])

    def test_a_code_works_only_once(self):
        self.explore("once")
        self.explore("once")            # seconds later: refused, then the next code
        self.assertEqual(len(set(code for _, code in Site.tries)), 2)

    def test_why_it_did_not_get_in(self):
        for way, secret, why, tries in (("page", "", "code_need", 0), ("email", SECRET, "code_email", 0), ("sms", SECRET, "code_sms", 0),
                                        ("page", "AAAABBBBCCCCDDDD", "code_refused", 2), ("page", SECRET, "", 0)):
            # Every code is wrong here, so the next one needn't be 30 seconds away.
            with self.subTest(why or "wrong password"), mock.patch.object(C, "STEP", 5):
                Site.tries.clear()
                with self.assertRaises(X.CannotExplore) as got:
                    self.explore(way, secret, "pw" if why else "no")
                self.assertEqual(got.exception.why, why)
                self.assertNotIn(SECRET, str(got.exception))
                self.assertEqual(len(Site.tries), tries)

    def see(self, body):
        self.driver.get("data:text/html;charset=utf-8," + quote(PAGE % ("", body)))
        return C.look(self.driver)

    def test_a_code_page(self):
        for body in ('<p>Two-step verification</p><input name=otp><button>Next</button>',
                     '<p>Enter the code from your authenticator app, or get one by email</p><input type=tel name=code><button>OK</button>',
                     '<input id=verificationCode><button>Go</button>', '<label>رمز التحقق <input></label><button>تأكيد</button>',
                     '<input type=password name=otp_code placeholder="One-time code"><button>Go</button>', "<input maxlength=1>" * 6):
            got = self.see(body)
            self.assertTrue(got["ask"] and not got["sent"], body)

    def test_not_a_code_page(self):
        for body in ('<input name=username><input type=password name=password>', '<input name=promo_code placeholder="Promo code">',
                     '<input name=q placeholder=Search><input name=postcode>', '<h1>Orders</h1><input name=code><input name=customer>',
                     '<input name=email><input type=password name=passcode placeholder=Passcode>', '<input name=captcha_code>',
                     '<form><input name=card><input name=exp><input placeholder="Security code"></form>',
                     '<p>Turn on two-factor sign-in</p><input name=display_name><input name=phone>'):
            self.assertFalse(self.see(body)["ask"], body)

    def test_a_code_that_was_sent(self):
        for text, by in (("We sent a code to your phone ending in 12", "sms"), ("We texted a code to the number of a@b.com", "sms"),
                         ("Check your email", "email"), ("Enter the SMS code", "sms"), ("أرسلنا رمز التحقق إلى بريدك الإلكتروني", "email"),
                         ("أرسلنا رمز التحقق إلى هاتفك", "sms"), ("تم إرسال رسالة بها رمز التحقق", "message")):
            got = self.see("<p>%s</p><input maxlength=6 autocomplete=one-time-code>" % text)
            self.assertEqual((got["ask"], got["sent"], got["len"]), (True, by, 6), text)

    def test_where_the_code_comes_from(self):
        mail = {"mail_user": "a@b.c", "mail_pass": "x"}
        for sent, have, want in (("", {"otp_secret": SECRET, "sms_code": "1234", **mail}, "app"), ("", mail, "email"), ("", {"sms_code": "1234"}, "sms"),
                                 ("message", {"otp_secret": SECRET, "sms_code": "1234"}, "sms"), ("email", {"otp_secret": SECRET, **mail}, "email"),
                                 ("sms", mail, None), ("message", {"otp_secret": SECRET}, None)):
            with mock.patch.dict(os.environ, {"OTP_SECRET": "", **{k: "" for k in C.ENV}}):
                codes = C.Codes(have)
            if want:
                self.assertEqual(codes.kind(sent), want)
            else:
                self.assertRaises(C.CodeProblem, codes.kind, sent)

    def test_the_button_is_the_one_that_sends(self):
        self.see('<p>Verification code</p><form><input name=otp><button>Resend code</button><button>Back</button><button>Verify</button></form>')
        self.assertEqual([b.text for b in self.driver.find_elements("css selector", "[data-qa-code-send]")], ["Verify"])


if __name__ == "__main__":
    unittest.main()
