"""The code that a site sends by email: a small IMAP server on this computer, and
the same mails read by Python and by the generated projects' JavaScript."""
import email.message
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import sign_in_mail as M  # noqa: E402


def mail(subject, text="", html=""):
    m = email.message.EmailMessage()
    m["Subject"], m["From"], m["To"] = subject, "shop@example.com", "qa@example.com"
    if text or not html:
        m.set_content(text)
        if html:
            m.add_alternative(html, subtype="html")
    else:
        m.set_content(html, subtype="html")
    return m.as_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


class Imap(socketserver.StreamRequestHandler):
    """Just the commands that the readers send. server.mails: what the inbox holds."""
    def handle(self):
        say = lambda text: self.wfile.write(text.encode() + b"\r\n")    # noqa: E731
        say("* OK ready")
        for line in iter(self.rfile.readline, b""):
            tag, _, rest = line.decode().strip().partition(" ")
            self.server.said.append(rest)
            mails, up = self.server.mails, rest.upper()
            if up.startswith("LOGIN") and '"app pw"' not in rest:
                say(tag + " NO wrong password: " + rest.split()[-1].strip('"'))
                continue
            if up == "CAPABILITY":
                say("* CAPABILITY IMAP4rev1")
            elif up.startswith("EXAMINE"):
                say("* %d EXISTS" % len(mails))
            elif up.startswith("UID SEARCH"):
                start = re.search(r"UID (\d+):\*", up[10:])
                found = [n for n in range(1, len(mails) + 1) if not start or n >= int(start.group(1))]
                say("* SEARCH " + " ".join(map(str, found or ([len(mails)] if mails else []))))    # "9:*" gives the last one
            elif up.startswith("UID FETCH"):
                n = int(rest.split()[2])
                say("* %d FETCH (UID %d BODY[] {%d}" % (n, n, len(mails[n - 1])))
                self.wfile.write(mails[n - 1])
                say(")")
            elif up == "LOGOUT":
                say("* BYE")
                say(tag + " OK")
                return
            say(tag + " OK done")


def server(*mails):
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Imap)
    srv.daemon_threads, srv.mails, srv.said = True, list(mails), []
    srv.place = "imap://127.0.0.1:%d" % srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# mail text, digits that the page has room for, the code
MAILS = [
    ("Your verification code is 482913", 0, "482913"),
    ("Your code:482913.", 0, "482913"),
    ("482 913 is your login code", 0, "482913"),
    ("G-482913 is your Google verification code.", 0, "482913"),
    ("Order 10023344 confirmed in 2026. Use code 5521 to sign in. Call 19555.", 4, "5521"),
    ("Order #10023344 of 2026. Security code: 482913. It expires in 10 minutes.", 0, "482913"),
    ("Your code\nOrder 555555 is waiting. Your sign-in code: 482913", 6, "482913"),
    ("Copyright 2026. Your PIN is 7731", 0, "7731"),
    ("رمز التحقق الخاص بك هو ٤٨٢٩١٣", 0, "482913"),
    ("كود التحقق 482913 صالح لمدة 10 دقائق", 6, "482913"),
    ("See https://shop.example.com/o/123456?id=654321 for details", 0, ""),
    ("Welcome to the shop, 2026 is here", 0, ""),
    ("Your code expires at 12:3045. Code 482913", 0, "482913"),
]
HTML = ("<html><head><style>.a{color:#123456;width:654321px}</style></head><body><p>Hello&nbsp;there</p><table><tr><td>Your one-time code"
        "</td></tr><tr><td><b>4</b><b>8</b><b>2</b><b>9</b><b>1</b><b>3</b></td></tr></table></body></html>")


class Reading(unittest.TestCase):
    def test_the_code_in_a_mail(self):
        for text, length, want in MAILS:
            self.assertEqual(M.pick(text, length), want, text)
        self.assertEqual(M.code_in("Sign in", "", HTML), "482913")

    def test_where_the_mailbox_is(self):
        for user, host, want in (("a@gmail.com", "", ("imap.gmail.com", 993, True)), ("a@outlook.com", "", ("outlook.office365.com", 993, True)),
                                 ("a@shop.example", "", ("imap.shop.example", 993, True)), ("a@x.y", "mail.x.y:1993", ("mail.x.y", 1993, True)),
                                 ("a@x.y", "imap://mail.x.y", ("mail.x.y", 993, True)),       # never without TLS, except on this computer
                                 ("a@x.y", "imap://127.0.0.1:3143", ("127.0.0.1", 3143, False))):
            self.assertEqual(M.server(user, host), want)
        self.assertEqual(M.clean_password("abcd efgh ijkl mnop"), "abcdefghijklmnop")
        self.assertEqual(M.clean_password("my own pass"), "my own pass")

    def test_only_mail_after_the_mark_counts(self):
        srv = server(mail("Old", "Your code is 111111"))
        box = M.Mailbox("qa@example.com", "app pw", srv.place)
        box.mark()
        self.assertEqual(box.code(6, wait=.2, sleep=lambda s: None), "")
        srv.mails += [mail("News", "Nothing here"), mail("Sign in", html=HTML)]
        self.assertEqual(box.code(6), "482913")
        self.assertFalse([c for c in srv.said if re.search(r"STORE|SELECT|DELETE|EXPUNGE|BODY\[", c)])      # nothing is changed
        srv.shutdown()

    def test_a_wrong_password_is_said_without_it(self):
        srv = server()
        with self.assertRaises(M.MailProblem) as got:
            M.Mailbox("qa@example.com", "secret-pw", srv.place).mark()
        self.assertIn("wrong password", str(got.exception))
        self.assertNotIn("secret-pw", str(got.exception))
        srv.shutdown()

    def test_every_generated_project_gets_the_reader(self):
        import automation_targets as A
        import engine as E
        login = {"url": "http://127.0.0.1:1/login", "env_code": {"CODE_MAIL_USER": "qa@example.com", "CODE_MAIL_PASS": "app pw", "CODE_SMS": "424242"}}
        seq = [{"story": {"id": 1, "title": "Shop"}, "bucket": 3, "cases": [
            {"title": "Home", "bucket": 3, "ctype": "interaction", "page_context": "app", "explicit_login_flow": False,
             "intents": [{"role": "assertion", "check": "url", "value": "contains|/app", "target": "t"}]}]}]
        with tempfile.TemporaryDirectory() as tmp:
            for build in (A.build_playwright_project, A.build_cypress_project):
                build(os.path.join(tmp, build.__name__), seq, {"base_url": "http://127.0.0.1:1/app", "login_url": login["url"], "env_code": login["env_code"]},
                      E._seed_locator_for_intent, E._HARVEST_JS)
            E.build_selfhealing_project(os.path.join(tmp, "java"), seq, "http://127.0.0.1:1/app", login=login)
            E.build_selfhealing_project(os.path.join(tmp, "java"), seq, "http://127.0.0.1:1/app", login=login)      # again: nothing is pruned
            files = {os.path.relpath(os.path.join(d, n), tmp).replace(os.sep, "/"): os.path.join(d, n) for d, _, names in os.walk(tmp) for n in names}
            readers = sorted(f for f in files if re.search(r"code-mail\.js|CodeMail\.java", f))
            self.assertEqual(len(readers), 3, readers)
            for name, path in files.items():
                with open(path, "rb") as f:
                    text = f.read()
                self.assertNotIn(b"__CODE_", text, name)
                self.assertEqual(b"app pw" in text, name.endswith("/.env"), name)
            for name in files:
                if name.endswith("/.gitignore"):
                    with open(files[name], encoding="utf-8") as f:
                        self.assertIn(".env", f.read())

    @unittest.skipUnless(shutil.which("node"), "Node isn't installed")
    def test_the_generated_reader_agrees(self):
        srv = server(mail("Old", "Your code is 111111"))
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in (("dotenv", "exports.config=()=>{};"),
                               # Stands in for the real package, which a project installs.
                               ("mailparser", "exports.simpleParser=async (b)=>{const s=b.toString();return {subject:/^Subject: (.*)$/m.exec(s)[1],"
                                              "text:s.slice(s.indexOf('\\r\\n\\r\\n'))}};")):
                os.makedirs(os.path.join(tmp, "node_modules", name))
                with open(os.path.join(tmp, "node_modules", name, "index.js"), "w", encoding="utf-8") as f:
                    f.write(text)
            with open(os.path.join(tmp, "code-mail.js"), "w", encoding="utf-8") as f:
                f.write(M.node_js())
            run = ("const m=require('./code-mail');const c=%s;(async()=>{const out={picks:c.map(x=>m.pick(x[0],x[1])),html:m.pick(m.plain(%s),0)};"
                   "out.mark=await m.mailMark();process.stdout.write('marked\\n');await new Promise(r=>process.stdin.once('data',r));"
                   "out.code=await m.mailCode(out.mark,6);process.env.CODE_MAIL_PASS='secret-pw';"
                   "out.problem=await m.mailMark().catch(e=>e.message);console.log(JSON.stringify(out));process.exit()})()"
                   % (json.dumps(MAILS), json.dumps(HTML)))
            proc = subprocess.Popen(["node", "-e", run], cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    encoding="utf-8", env=dict(os.environ, CODE_MAIL_USER="qa@example.com", CODE_MAIL_PASS="app pw",
                                                              CODE_MAIL_HOST=srv.place))
            first = proc.stdout.readline()
            srv.mails.append(mail("Sign in", "Your code is 482913"))
            out, err = proc.communicate("go\n", timeout=40)
        self.assertEqual(first, "marked\n", err)
        got = json.loads(out)
        self.assertEqual(got["picks"], [want for _, _, want in MAILS])
        self.assertEqual((got["html"], got["mark"], got["code"]), ("482913", 2, "482913"))
        self.assertIn("wrong password", got["problem"])
        self.assertNotIn("secret-pw", got["problem"])
        srv.shutdown()


if __name__ == "__main__":
    unittest.main()
