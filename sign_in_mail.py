"""The verification code that a site sends by email, read from a test mailbox.

The same reader three times, next to each other because they must agree: here for
Explore, inspection and replay, NODE_JS for the generated Playwright and Cypress
projects, JAVA for Selenium. mark() before the password is sent, then code()
looks only at mail that arrived after it. Nothing in the mailbox is changed.
"""
from __future__ import annotations

import html
import re
import time

WAIT = 60       # seconds for the mail to arrive
SERVERS = {"googlemail.com": "imap.gmail.com", "hotmail.com": "outlook.office365.com", "outlook.com": "outlook.office365.com",
           "live.com": "outlook.office365.com", "yahoo.com": "imap.mail.yahoo.com", "icloud.com": "imap.mail.me.com",
           "me.com": "imap.mail.me.com"}

_KEY = re.compile(r"code|otp|\bpin\b|verif|رمز|كود|c[óo]digo|\bkod|doğrula|bestätig", re.I)
_OTHER = re.compile(r"(?:order|invoice|booking|ticket|ref(?:erence)?|phone|tel|call|account|طلب|فاتورة|هاتف)[^\d\n]{0,12}$", re.I)
_NUMBER = re.compile(r"(?<![\w#@.,/+=-])(?<!\d:)(\d{3}[ -]\d{3}|\d{4,8})(?![\w@/=-]|[.,:]\d)", re.ASCII)
_BLOCK = re.compile(r"<!--.*?-->|<(style|script|head)\b.*?</\1>", re.I | re.S)
_BREAK = re.compile(r"<(?:br|/p|/div|/td|/tr|/h\d|/li)\b[^>]*>", re.I)


class MailProblem(Exception):
    """The mailbox couldn't be opened. Its text never holds the password."""


def server(user, host=""):
    """(host, port, tls) from what was filled in, else from the address."""
    host = (host or "").strip()
    local = re.fullmatch(r"imap://(localhost|127\.0\.0\.1):(\d+)", host)       # a mail catcher on this computer
    if local:
        return local.group(1), int(local.group(2)), False
    host = re.sub(r"^imaps?://", "", host).strip("/")
    domain = (user or "").rpartition("@")[2].strip().lower()
    host = host or SERVERS.get(domain) or ("imap." + domain if domain else "")
    name, _, port = host.partition(":")
    return name, int(port) if port.isdigit() else 993, True


def clean_password(text):
    """An app password as the site shows it, 'abcd efgh ijkl mnop', without its spaces."""
    text = str(text or "").strip()
    return text.replace(" ", "") if re.fullmatch(r"(?:\w{4} ){3}\w{4}", text) else text


def plain(source):
    """The words of an HTML mail."""
    return html.unescape(re.sub(r"<[^>]*>", "", _BREAK.sub("\n", _BLOCK.sub(" ", source or ""))))


def pick(text, length=0):
    """The verification code in a mail, '' when there is none. length: how many
    digits the page has room for (0 = unknown)."""
    text = "".join(str("٠١٢٣٤٥٦٧٨٩".index(c)) if c in "٠١٢٣٤٥٦٧٨٩" else c for c in text or "")
    text = re.sub(r"\b[A-Z]{1,3}-(?=\d)", "", text)                             # G-123456
    best, found = 0, ""
    for m in _NUMBER.finditer(text):
        code = re.sub(r"\D", "", m.group(1))
        score = 2 if len(code) == 6 else 0
        if length:
            score += 8 if len(code) == length else -4
        if _KEY.search(text[max(0, m.start() - 60):m.start()]):
            score += 4
        if _KEY.search(text[m.end():m.end() + 40]):
            score += 2
        if _OTHER.search(text[max(0, m.start() - 24):m.start()]):       # an order number
            score -= 5
        if re.fullmatch(r"(?:19|20)\d\d", code):
            score -= 6
        if score > best:
            best, found = score, code
    return found


def _text(raw):
    """Subject, plain text and HTML of a mail."""
    import email
    import email.policy
    mail = email.message_from_bytes(raw, policy=email.policy.default)

    def body(kind):
        try:
            part = mail.get_body((kind,))
            return part.get_content() if part else ""
        except Exception:
            return ""
    return str(mail["subject"] or ""), body("plain"), body("html")


def code_in(subject, text, source, length=0):
    return pick(subject + "\n" + text, length) or pick(subject + "\n" + plain(source), length)


class Mailbox:
    def __init__(self, user, password, host=""):
        self.user, self.password, self.host = (user or "").strip(), clean_password(password), host
        self.after = None

    def _open(self):
        import imaplib
        host, port, tls = server(self.user, self.host)
        if not host:
            raise MailProblem("no mail server")
        try:
            box = imaplib.IMAP4_SSL(host, port, timeout=20) if tls else imaplib.IMAP4(host, port, timeout=20)
        except Exception as exc:
            raise MailProblem("%s: %s" % (host, type(exc).__name__)) from None
        try:
            box.login(self.user, self.password)
            box.select("INBOX", readonly=True)
            return box
        except Exception as exc:
            said = (exc.args[0] if exc.args else b"") or b""
            said = said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said)
            self._close(box)
            raise MailProblem("%s: %s" % (host, said.replace(self.password or "\0", "***")[:160] or type(exc).__name__)) from None

    @staticmethod
    def _close(box):
        try:
            box.logout()
        except Exception:
            pass

    @staticmethod
    def _next(box):
        kind, got = box.uid("SEARCH", None, "ALL")
        seen = [int(n) for n in (got[0] or b"").split()] if kind == "OK" else []
        return max(seen or [0]) + 1

    def mark(self):
        """Remember what is there now: only later mail counts."""
        box = self._open()
        try:
            self.after = self._next(box)
        finally:
            self._close(box)
        return self.after

    def code(self, length=0, should_stop=None, wait=WAIT, sleep=time.sleep):
        """The code of the newest mail since mark(), '' when none came in time."""
        box, end, read = self._open(), time.monotonic() + wait, set()
        try:
            while time.monotonic() < end and not (should_stop and should_stop()):
                box.noop()
                _, got = box.uid("SEARCH", None, "UID %d:*" % (self.after or 1))
                for uid in sorted((int(n) for n in (got[0] or b"").split()), reverse=True):
                    if uid < (self.after or 1) or uid in read:      # "9:*" also gives the last one before 9
                        continue
                    _, parts = box.uid("FETCH", str(uid), "(BODY.PEEK[])")
                    read.add(uid)
                    raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), b"")
                    found = code_in(*_text(raw), length=length)
                    if found:
                        self.after = uid + 1
                        return found
                sleep(2)
        except MailProblem:
            raise
        except Exception as exc:
            raise MailProblem("the mailbox closed: %s" % type(exc).__name__) from None
        finally:
            self._close(box)
        return ""


NODE_JS = r"""// The verification code that the site sends by email, read from the test mailbox
// (CODE_MAIL_USER / CODE_MAIL_PASS / CODE_MAIL_HOST in .env). Only mail that
// arrived after mailMark() counts, and nothing in the mailbox is changed.
require('dotenv').config();
const net = require('net');
const tls = require('tls');

const SERVERS = __SERVERS__;
const KEY = /code|otp|\bpin\b|verif|رمز|كود|c[óo]digo|\bkod|doğrula|bestätig/i;
const OTHER = /(?:order|invoice|booking|ticket|ref(?:erence)?|phone|tel|call|account|طلب|فاتورة|هاتف)[^\d\n]{0,12}$/i;
const NUMBER = /(?<![\w#@.,\/+=-])(?<!\d:)(\d{3}[ -]\d{3}|\d{4,8})(?![\w@\/=-]|[.,:]\d)/g;

function server() {
  const user = process.env.CODE_MAIL_USER || '', given = (process.env.CODE_MAIL_HOST || '').trim();
  const local = /^imap:\/\/(localhost|127\.0\.0\.1):(\d+)$/.exec(given);   // a mail catcher on this computer
  if (local) return { host: local[1], port: +local[2], secure: false };
  const domain = user.slice(user.lastIndexOf('@') + 1).trim().toLowerCase();
  const host = given.replace(/^imaps?:\/\//, '').replace(/\/+$/, '') || SERVERS[domain] || 'imap.' + domain;
  const [name, port] = host.split(':');
  return { host: name, port: /^\d+$/.test(port || '') ? +port : 993, secure: true };
}

const ENTITY = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };
const plain = (html) => String(html || '').replace(/<!--[\s\S]*?-->|<(style|script|head)\b[\s\S]*?<\/\1>/gi, ' ')
  .replace(/<(?:br|\/p|\/div|\/td|\/tr|\/h\d|\/li)\b[^>]*>/gi, '\n').replace(/<[^>]*>/g, '')
  .replace(/&(?:#(\d+)|#x([0-9a-f]+)|(\w+));/gi, (all, d, x, n) =>
    (d || x ? String.fromCodePoint(parseInt(d || x, d ? 10 : 16)) : ENTITY[n] || all));

function pick(text, length) {
  text = String(text || '').replace(/[٠-٩]/g, (c) => '٠١٢٣٤٥٦٧٨٩'.indexOf(c)).replace(/\b[A-Z]{1,3}-(?=\d)/g, '');
  let best = 0, found = '';
  for (const m of text.matchAll(NUMBER)) {
    const code = m[1].replace(/\D/g, ''), end = m.index + m[0].length;
    let score = code.length === 6 ? 2 : 0;
    if (length) score += code.length === length ? 8 : -4;
    if (KEY.test(text.slice(Math.max(0, m.index - 60), m.index))) score += 4;
    if (KEY.test(text.slice(end, end + 40))) score += 2;
    if (OTHER.test(text.slice(Math.max(0, m.index - 24), m.index))) score -= 5;     // an order number
    if (/^(19|20)\d\d$/.test(code)) score -= 6;
    if (score > best) { best = score; found = code; }
  }
  return found;
}

// Just enough IMAP: one command at a time; the answer is its lines and literals.
function open() {
  const to = server(), quote = (s) => '"' + String(s).replace(/[\\"]/g, '\\$&') + '"';
  let pass = (process.env.CODE_MAIL_PASS || '').trim();
  if (/^(\w{4} ){3}\w{4}$/.test(pass)) pass = pass.replace(/ /g, '');
  return new Promise((resolve, reject) => {
    const sock = to.secure ? tls.connect({ host: to.host, port: to.port, servername: to.host }) : net.connect(to.port, to.host);
    let buf = Buffer.alloc(0), lines = [], literals = [], line = '', skip = 0, waiting = null, count = 0;
    const fail = (why) => {
      const e = new Error('Sign-in: the test mailbox could not be read (' + to.host + ': ' + why + ').');
      sock.destroy(); reject(e); if (waiting) waiting.no(e);
    };
    sock.setTimeout(20000, () => fail('no answer'));
    sock.on('error', (e) => fail(e.code || 'connection failed'));
    sock.on('close', () => fail('connection closed'));
    const send = (text) => new Promise((ok, no) => {
      lines = []; literals = []; waiting = { tag: 'q' + (++count), ok, no };
      sock.write(waiting.tag + ' ' + text + '\r\n');
    });
    const box = { send, close() { sock.removeAllListeners('close'); try { sock.end('bye LOGOUT\r\n'); } catch (e) {} } };
    let greeted = false;
    sock.on('data', (d) => {
      buf = Buffer.concat([buf, d]);
      for (;;) {
        if (skip) {
          if (buf.length < skip) return;
          literals.push(buf.subarray(0, skip)); buf = buf.subarray(skip); skip = 0;
        }
        const at = buf.indexOf('\r\n');
        if (at < 0) return;
        const part = buf.subarray(0, at).toString('utf8');
        buf = buf.subarray(at + 2); line += part;
        const size = /\{(\d+)\}$/.exec(part);
        if (size) { skip = +size[1]; if (skip) continue; literals.push(Buffer.alloc(0)); continue; }
        const full = line; line = '';
        if (!greeted) {
          greeted = true;
          send('LOGIN ' + quote(process.env.CODE_MAIL_USER) + ' ' + quote(pass)).then(() => send('EXAMINE INBOX')).then(() => resolve(box), reject);
          continue;
        }
        if (waiting && full.startsWith(waiting.tag + ' ')) {
          const w = waiting, said = full.slice(w.tag.length + 1); waiting = null;
          if (/^OK/i.test(said)) w.ok({ lines, literals });
          else { box.close(); w.no(new Error('Sign-in: the test mailbox could not be read (' + to.host + ': ' + said.split(pass || '\0').join('***').slice(0, 160) + ').')); }
        } else lines.push(full);
      }
    });
  });
}
const uids = (r) => r.lines.filter((l) => /^\* SEARCH/i.test(l)).join(' ').match(/\d+/g) || [];

// The number that the next mail will get. Before the password is sent.
async function mailMark() {
  const box = await open();
  try { return Math.max(0, ...uids(await box.send('UID SEARCH ALL')).map(Number)) + 1; } finally { box.close(); }
}

// The code of the newest mail from `after` on, '' when none came within a minute.
async function mailCode(after, length) {
  const box = await open(), end = Date.now() + 60000, read = new Set();
  try {
    while (Date.now() < end) {
      await box.send('NOOP');
      const all = uids(await box.send('UID SEARCH UID ' + after + ':*')).map(Number).sort((a, b) => b - a);
      for (const uid of all) {
        if (uid < after || read.has(uid)) continue;
        read.add(uid);
        const raw = (await box.send('UID FETCH ' + uid + ' (BODY.PEEK[])')).literals[0] || Buffer.alloc(0);
        const mail = await require('mailparser').simpleParser(raw, { skipHtmlToText: true });
        const code = pick((mail.subject || '') + '\n' + (mail.text || ''), length) || pick((mail.subject || '') + '\n' + plain(mail.html), length);
        if (code) return code;
      }
      await new Promise((r) => setTimeout(r, 2000));
    }
  } finally { box.close(); }
  return '';
}
module.exports = { mailMark, mailCode, pick, plain };
"""

JAVA = r"""package __PKG__.core;

import jakarta.mail.*;
import java.util.*;
import java.util.regex.*;

/** The verification code that the site sends by email, read from the test mailbox
 *  (CODE_MAIL_USER / CODE_MAIL_PASS / CODE_MAIL_HOST in .env). Only mail that
 *  arrived after mark() counts, and nothing in the mailbox is changed. */
public final class CodeMail {
    private CodeMail() {}
    private static final Map<String, String> SERVERS = new HashMap<>();
    static {
__SERVERS__
    }
    private static final int FLAGS = Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE;
    private static final Pattern KEY = Pattern.compile("code|otp|\\bpin\\b|verif|رمز|كود|c[óo]digo|\\bkod|doğrula|bestätig", FLAGS);
    private static final Pattern OTHER = Pattern.compile("(?:order|invoice|booking|ticket|ref(?:erence)?|phone|tel|call|account|طلب|فاتورة|هاتف)[^\\d\\n]{0,12}$", FLAGS);
    private static final Pattern NUMBER =
        Pattern.compile("(?<![\\w#@.,/+=-])(?<!\\d:)(\\d{3}[ -]\\d{3}|\\d{4,8})(?![\\w@/=-]|[.,:]\\d)");

    public static boolean isSet() { return Config.getenv("CODE_MAIL_USER") != null && Config.getenv("CODE_MAIL_PASS") != null; }

    static String plain(String html) {
        String s = html == null ? "" : html;
        s = Pattern.compile("<!--.*?-->|<(style|script|head)\\b.*?</\\1>", FLAGS | Pattern.DOTALL).matcher(s).replaceAll(" ");
        s = Pattern.compile("<(?:br|/p|/div|/td|/tr|/h\\d|/li)\\b[^>]*>", FLAGS).matcher(s).replaceAll("\n").replaceAll("<[^>]*>", "");
        Matcher m = Pattern.compile("&#(\\d{1,7});").matcher(s);
        StringBuffer out = new StringBuffer();
        while (m.find()) {
            int c = Integer.parseInt(m.group(1));
            m.appendReplacement(out, Matcher.quoteReplacement(Character.isValidCodePoint(c) ? new String(Character.toChars(c)) : ""));
        }
        m.appendTail(out);
        return out.toString().replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&amp;", "&");
    }

    static String pick(String text, int length) {
        StringBuilder ascii = new StringBuilder();
        for (char c : (text == null ? "" : text).toCharArray()) ascii.append(c >= '\u0660' && c <= '\u0669' ? (char) (c - '\u0660' + '0') : c);
        String s = ascii.toString().replaceAll("\\b[A-Z]{1,3}-(?=\\d)", "");
        int best = 0;
        String found = "";
        Matcher m = NUMBER.matcher(s);
        while (m.find()) {
            String code = m.group(1).replaceAll("\\D", "");
            int score = code.length() == 6 ? 2 : 0;
            if (length > 0) score += code.length() == length ? 8 : -4;
            if (KEY.matcher(s.substring(Math.max(0, m.start() - 60), m.start())).find()) score += 4;
            if (KEY.matcher(s.substring(m.end(), Math.min(s.length(), m.end() + 40))).find()) score += 2;
            if (OTHER.matcher(s.substring(Math.max(0, m.start() - 24), m.start())).find()) score -= 5;     // an order number
            if (code.matches("(19|20)\\d\\d")) score -= 6;
            if (score > best) { best = score; found = code; }
        }
        return found;
    }

    private static String part(Part p, String kind) throws Exception {
        if (p.isMimeType(kind)) return String.valueOf(p.getContent());
        if (p.isMimeType("multipart/*")) {
            Multipart all = (Multipart) p.getContent();
            for (int i = 0; i < all.getCount(); i++) {
                String s = part(all.getBodyPart(i), kind);
                if (!s.isEmpty()) return s;
            }
        }
        return "";
    }

    private static Folder open() {
        String user = Config.getenv("CODE_MAIL_USER"), pass = String.valueOf(Config.getenv("CODE_MAIL_PASS")).trim();
        if (pass.matches("(\\w{4} ){3}\\w{4}")) pass = pass.replace(" ", "");
        String host = Config.getenv("CODE_MAIL_HOST") == null ? "" : Config.getenv("CODE_MAIL_HOST").trim();
        boolean secure = !host.matches("imap://(localhost|127\\.0\\.0\\.1):\\d+");     // a mail catcher on this computer
        String domain = user.substring(user.lastIndexOf('@') + 1).trim().toLowerCase(Locale.ROOT);
        host = host.replaceAll("^imaps?://", "").replaceAll("/+$", "");
        if (host.isEmpty()) host = SERVERS.getOrDefault(domain, "imap." + domain);
        int port = 993;
        if (host.matches(".+:\\d+")) {
            port = Integer.parseInt(host.substring(host.lastIndexOf(':') + 1));
            host = host.substring(0, host.lastIndexOf(':'));
        }
        String kind = secure ? "imaps" : "imap";
        Properties p = new Properties();
        for (String k : new String[] {"connectiontimeout", "timeout"}) p.put("mail." + kind + "." + k, "20000");
        p.put("mail." + kind + ".ssl.checkserveridentity", "true");
        try {
            Store store = Session.getInstance(p).getStore(kind);
            store.connect(host, port, user, pass);
            Folder box = store.getFolder("INBOX");
            box.open(Folder.READ_ONLY);
            return box;
        } catch (Exception e) {
            throw new IllegalStateException("Sign-in: the test mailbox could not be read (" + host + ": "
                + String.valueOf(e.getMessage()).replace(pass, "***") + ").");
        }
    }

    private static void close(Folder box) {
        try { box.close(false); } catch (Exception ignored) {}
        try { box.getStore().close(); } catch (Exception ignored) {}
    }

    /** The number that the next mail will get. Before the password is sent. */
    public static long mark() {
        Folder box = open();
        try {
            int n = box.getMessageCount();
            return n == 0 ? 1 : ((UIDFolder) box).getUID(box.getMessage(n)) + 1;
        } catch (MessagingException e) {
            throw new IllegalStateException("Sign-in: the test mailbox could not be read (" + e.getMessage() + ").");
        } finally { close(box); }
    }

    /** The code of the newest mail from `after` on, "" when none came within a minute. */
    public static String code(long after, int length) {
        Folder box = open();
        Set<Long> read = new HashSet<>();
        try {
            for (long end = System.currentTimeMillis() + 60000; System.currentTimeMillis() < end; Thread.sleep(2000)) {
                box.getMessageCount();                  // asks the server for new mail
                Message[] all = ((UIDFolder) box).getMessagesByUID(after, UIDFolder.LASTUID);
                for (int i = all.length - 1; i >= 0; i--) {
                    if (all[i] == null) continue;
                    long uid = ((UIDFolder) box).getUID(all[i]);
                    if (uid < after || !read.add(uid)) continue;
                    String subject = all[i].getSubject() == null ? "" : all[i].getSubject();
                    String found = pick(subject + "\n" + part(all[i], "text/plain"), length);
                    if (found.isEmpty()) found = pick(subject + "\n" + plain(part(all[i], "text/html")), length);
                    if (!found.isEmpty()) return found;
                }
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (Exception e) {
            throw new IllegalStateException("Sign-in: the test mailbox could not be read (" + e.getMessage() + ").");
        } finally { close(box); }
        return "";
    }
}
"""


def node_js():
    import json
    return NODE_JS.replace("__SERVERS__", json.dumps(SERVERS))


def java(pkg):
    return JAVA.replace("__PKG__", pkg).replace("__SERVERS__", "\n".join(
        '        SERVERS.put("%s", "%s");' % kv for kv in SERVERS.items()))
