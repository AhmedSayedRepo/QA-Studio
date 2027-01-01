"""The verification code after the password: a small site with two-factor sign-in
in a real Chrome, and what the page script takes for a code field."""
import http.server
import json
import os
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
    """/<way>/login. Ways: page, once (each code works once), boxes, beside, dialog, message, plain."""
    used, tries = set(), []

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
        said = "We sent a code to your email a***@b.com." if way == "message" else "Open your authenticator app."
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
            return self.go("/%s/%s" % (way, ("app" if way == "plain" else "code") if good else "login"), "in" if way == "plain" and good else "")
        self.tries.append((way, code))
        if code == E._totp(SECRET) and not (way == "once" and code in self.used):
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

    def explore(self, way, secret=SECRET, password="pw"):
        with mock.patch.dict(os.environ, {"OTP_SECRET": ""}):
            return X.explore("%s/%s/app" % (self.base, way), {"url": "%s/%s/login" % (self.base, way), "user": "demo", "password": password,
                                                              "otp_secret": secret}, limit=5)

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
        for way, secret, why, tries in (("page", "", "code_need", 0), ("message", SECRET, "code_message", 0),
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
        for text in ("We sent a code to your phone ending in 12", "Check your email", "أرسلنا رمز التحقق إلى بريدك الإلكتروني",
                     "Wir haben einen Code an Ihre E-Mail gesendet"):
            got = self.see("<p>%s</p><input autocomplete=one-time-code>" % text)
            self.assertTrue(got["ask"] and (got["sent"] or text.startswith("Wir")), text)

    def test_the_button_is_the_one_that_sends(self):
        self.see('<p>Verification code</p><form><input name=otp><button>Resend code</button><button>Back</button><button>Verify</button></form>')
        self.assertEqual([b.text for b in self.driver.find_elements("css selector", "[data-qa-code-send]")], ["Verify"])


if __name__ == "__main__":
    unittest.main()
