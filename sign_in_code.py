"""The verification code after the password (two-factor sign-in).

One page script finds the code field, so that Explore, inspection, replay and the
generated Selenium, Playwright and Cypress projects all see the same page the
same way. It marks what it found: data-qa-code="0", "1", ... on the field (or on
one box per digit) and data-qa-code-send on the button.

Where the code comes from: an authenticator app (RFC 6238, from OTP_SECRET), a
test mailbox (sign_in_mail.py), or the fixed SMS code of a test environment.
What the page says decides; a code is never guessed.
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import parse_qs, urlsplit

import sign_in_mail

# function(document, tried) -> {n, len, ask, password, sent, fresh, ready}
#   n         code inputs found (4-8 = one box per digit)
#   ask       the page does nothing but ask for a code
#   password  a login password field is shown
#   len       how many digits fit (0 = the page doesn't say)
#   sent      how the page says it sent the code: 'email', 'sms', 'message' (one of both) or ''
#   fresh     nothing was typed since this page loaded (tried=true sets that)
CODE_FN = r"""function (doc, tried) {
  var win = doc.defaultView || window, i, k;
  if (tried) win.__qaCodeTried = true;
  function shown(e) {
    var r = e.getBoundingClientRect(), s = win.getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  }
  function list(css, root) { return Array.prototype.slice.call((root || doc).querySelectorAll(css)); }
  function words(e) {
    var t = [e.name, e.id, e.placeholder, e.title, e.getAttribute('aria-label'), e.getAttribute('formcontrolname')];
    for (k = 0; e.labels && k < e.labels.length; k++) t.push(e.labels[k].innerText);
    String(e.getAttribute('aria-labelledby') || '').split(/\s+/).forEach(function (id) {
      var l = id && doc.getElementById(id); if (l) t.push(l.innerText); });
    return t.join(' ').replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_\-.\[\]\s]+/g, ' ').toLowerCase();
  }
  var STRONG = /one ?time ?(code|pass|pin)|(^| )(otp|totp|otc|mfa|2fa)( ?code)?\d{0,2}( |$)|(two|2) ?(factor|step)|authenticat(or|ion) ?code|(verification|verify|security|auth|login|sms) ?(code|pin|token)|(رمز|كود) (التحقق|الأمان|المصادقة|التأكيد)|code de (v.rification|s.curit.)|c.digo de (verificaci.n|seguridad)|(best.tigungs|sicherheits|verifizierungs)code|(do.rulama|g.venlik) kodu|(verificatie|beveiligings)code/;
  var WEAK = /(^| )(pass ?code|code|pin|token|c.digo|kod|kodu|الرمز|رمز|الكود|كود)\d{0,2}( |$)/;
  var NOT = /promo|coupon|discount|voucher|gift|post ?code|postal|zip|country|referr|invit|captcha|area code|dial|cvv|cvc|card|خصم|قسيمة|بريدي/;
  var PAGE = /(two|2|multi).?(factor|step)|authenticator|verification code|security code|one.?time|verify (it.?s you|your identity)|\d.?digit|رمز التحقق|كود التحقق|خطوتين|المصادقة|double authentification|v.rification|verificaci.n|zwei.?faktor|best.tigung|do.rulama|tweestaps|verificatie/i;
  var SENT = /(\bsent\b|texted|e-?mailed|أرسلنا|أرسل|تم إرسال|envoy|enviad|enviamos|gesendet|geschickt|g.nder|verzonden|gestuurd)[^.\n]{0,90}(e-?mail|inbox|sms|text message|phone|mobile|number|@|\*\*|••|بريد|رسالة|هاتف|جوال|موبايل|رقم|t.l.phone|correo|tel.fono|handy|telefon|eposta|e-posta|telefoon)|check your (e-?mail|inbox|phone|messages)|(sms|text message|e-?mail) (verification |security |login )?code|(e-?mail|sms|text message)[^.\n]{0,60}(\bsent\b|gönderildi|gesendet|verzonden)|(بريدك|هاتفك|جوالك)[^.\n]{0,40}(رمز|كود)/i;
  var APP = /authenticator|authentication app|تطبيق المصادقة|application d.authentification|aplicaci.n de autenticaci.n|authentifizierungs-?app|do.rulay.c.|kimlik do.rulama uygulamas|authenticatie-?app/i;
  list('[data-qa-code],[data-qa-code-send]').forEach(function (e) {
    e.removeAttribute('data-qa-code'); e.removeAttribute('data-qa-code-send'); });
  var text = doc.body ? String(doc.body.innerText || '').slice(0, 6000) : '';
  var inputs = list('input,textarea').filter(function (e) {
    return !/^(hidden|checkbox|radio|submit|button|image|reset|file|range|color|search)$/.test(e.type) && shown(e) && !e.disabled && !e.readOnly; });
  var single = inputs.filter(function (e) { return e.maxLength === 1; });
  var page = PAGE.test(text) || PAGE.test(doc.title || '');
  var codes = inputs.filter(function (e) {
    if (e.tagName !== 'INPUT' || e.type === 'email') return false;
    if (single.length >= 4 && single.length <= 8 && single.indexOf(e) >= 0) return true;
    if (/one-time-code/.test(e.getAttribute('autocomplete') || '')) return true;
    var w = words(e);
    if (NOT.test(w)) return false;
    return STRONG.test(w) || (e.type !== 'password' && page && WEAK.test(w));
  });
  if (codes.length < 4 || codes.length > 8) codes = codes.slice(0, 1);
  var password = false, others = 0;
  inputs.forEach(function (e) {
    if (codes.indexOf(e) >= 0) return;
    if (e.type === 'password') password = true;
    else if (e.type !== 'email' && !/user|login|e ?mail|المستخدم|البريد/.test(words(e))) others++;
  });
  for (i = 0; i < codes.length; i++) codes[i].setAttribute('data-qa-code', String(i));
  if (codes.length) {
    var form = codes[0].form, send = null, box, GO = /verif|confirm|continu|submit|sign ?in|log ?in|next|validat|send code|تحقق|تأكيد|تاكيد|متابعة|دخول|إرسال|التالي|valider|suivant|siguiente|enviar|acceder|weiter|anmelden|best.tig|do.rula|onayla|devam|giri.|bevestig|volgende|inloggen|doorgaan/i;
    var NO = /resend|again|back|cancel|another|other|different|help|lost|copy|إعادة|رجوع|إلغاء|أخرى|renvoyer|annuler|retour|reenviar|cancelar|volver|erneut|zur.ck|abbrechen|tekrar|iptal|geri|opnieuw|annuleren|terug/i;
    // The nearest button: the login form can still be behind a code dialog.
    for (box = codes[0].parentElement; box && !send; box = box === form ? null : box.parentElement) {
      var buttons = list('button,input[type=submit],input[type=button],[role=button]', box).filter(function (e) {
        return shown(e) && !NO.test(e.innerText || e.value || e.getAttribute('aria-label') || ''); });
      send = buttons.filter(function (e) { return GO.test(e.innerText || e.value || e.getAttribute('aria-label') || ''); })[0]
        || (box === form ? buttons.filter(function (e) { return e.type === 'submit'; })[0] : null);
    }
    if (send) send.setAttribute('data-qa-code-send', '1');
  }
  var said = APP.test(text) ? null : SENT.exec(text), sent = '', room = codes.length > 1 ? codes.length : codes.length ? codes[0].maxLength : 0;
  if (said) {
    sent = /texted/i.test(said[0]) ? 'sms' : /e-?mail|inbox|@|بريد|correo|eposta|e-posta/i.test(said[0]) ? 'email'
      : /sms|text|phone|mobile|number|هاتف|جوال|موبايل|رقم|t.l.phone|tel.fono|handy|telefon|telefoon/i.test(said[0]) ? 'sms' : 'message';
  }
  return { n: codes.length, len: room >= 4 && room <= 8 ? room : 0, ask: codes.length > 0 && others === 0, password: password,
           sent: sent, fresh: !win.__qaCodeTried, ready: doc.readyState === 'complete' };
}"""
CODE_JS = "return (" + CODE_FN + ")(document, arguments[0]);"

STEP = 30           # seconds a code is valid
SETTLE = 3          # how long the code page may take to follow the login form
ANSWER = 10         # how long the site may take to accept a code
_last = {}          # secret -> the 30 seconds whose code was typed last
_once = set()       # secrets of sites that take each code only once


class CodeProblem(Exception):
    """Why the code step wasn't passed. why: a key of TEXT."""
    TEXT = {
        "need": "the site asks for a verification code. Fill in the two-factor settings (or OTP_SECRET in the project's .env)",
        "email": "the site sent the verification code by email. Fill in the test mailbox in the two-factor settings",
        "sms": "the site sent the verification code by SMS. Fill in the test environment's fixed SMS code in the two-factor settings",
        "mailbox": "the test mailbox couldn't be read",
        "nomail": "no email with a verification code arrived in the test mailbox within a minute",
        "refused": "the site didn't accept the verification code. Check the two-factor settings and that this computer's clock is right",
    }

    def __init__(self, why, more=""):
        super().__init__(self.TEXT[why] + (" (%s)" % more if more else ""))
        self.why, self.more = why, more


# The project's .env key -> the key in a login dict.
ENV = {"CODE_MAIL_HOST": "mail_host", "CODE_MAIL_USER": "mail_user", "CODE_MAIL_PASS": "mail_pass", "CODE_SMS": "sms_code"}


def settings(app, project_dir=""):
    """The mailbox and the SMS code from the app, else from the project's .env."""
    import engine as E
    out = {}
    for env, key in ENV.items():
        value = getattr(app, "auto_" + key, "")
        value = value.strip() if isinstance(value, str) else ""
        out[key] = sign_in_mail.clean_password(value) if key == "mail_pass" else value
    if not any(out.values()):
        out = {key: E.read_env_value(project_dir, env) for env, key in ENV.items()}
    return out


def env_values(app):
    """What was filled in on the screen, for the project's .env."""
    got = settings(app)
    return {env: got[key] for env, key in ENV.items() if got[key]}


def typed(app):
    """Site secrets typed in this session, to be masked wherever text is kept or sent."""
    values = [getattr(app, k, "") or "" for k in ("auto_login_pass", "auto_otp_secret", "auto_mail_pass")]
    return tuple(v for v in values if isinstance(v, str) and len(v) >= 4)


class Codes:
    """The ways this sign-in can get a code."""
    def __init__(self, login=None):
        import engine as E
        login = dict(login or {})
        for env, key in ENV.items():
            login[key] = str(os.environ.get(env) or login.get(key) or "").strip()
        self.secret, self.sms = clean_secret(E._otp_secret(login)), login["sms_code"]
        self.mail = sign_in_mail.Mailbox(login["mail_user"], login["mail_pass"], login["mail_host"]) if login["mail_user"] and login["mail_pass"] else None
        self.problem = ""

    def __bool__(self):
        return bool(self.secret or self.mail or self.sms)

    def mark(self):
        """Before the password is sent: mail that is there already has no new code."""
        if self.mail:
            try:
                self.problem = ""
                self.mail.mark()
            except sign_in_mail.MailProblem as exc:
                self.problem = str(exc)         # matters only when the site asks for a code

    def kind(self, sent):
        """app, email or sms: what the page says, else what is filled in."""
        have = [k for k, v in (("app", self.secret), ("email", self.mail), ("sms", self.sms)) if v]
        if sent in ("email", "sms"):
            if sent not in have:
                raise CodeProblem(sent)
            return sent
        have = [k for k in have if k != "app" or sent != "message"]
        if not have:
            raise CodeProblem("email" if sent else "need")
        return have[0]

    def from_mail(self, length, should_stop=None):
        try:
            if self.problem:
                raise sign_in_mail.MailProblem(self.problem)
            code = self.mail.code(length, should_stop)
        except sign_in_mail.MailProblem as exc:
            raise CodeProblem("mailbox", str(exc)) from None
        if not code and not (should_stop and should_stop()):
            raise CodeProblem("nomail")
        return code


def generated_text(why):
    """The same reason, for the log of a generated project."""
    return ("Sign-in: " + CodeProblem.TEXT[why]).replace(
        "Fill in the two-factor settings (or OTP_SECRET in the project's .env)", "Fill in OTP_SECRET in .env").replace(
        "the test mailbox in the two-factor settings", "CODE_MAIL_USER and CODE_MAIL_PASS in .env").replace(
        "the test environment's fixed SMS code in the two-factor settings", "CODE_SMS in .env").replace(
        "the two-factor settings", "OTP_SECRET / CODE_SMS in .env") + "."


def clean_secret(text):
    """The Base32 secret in what was pasted (spaces, or the whole otpauth:// link
    of the QR code); '' when it isn't one, such as today's 6-digit code."""
    text = str(text or "").strip()
    if text.lower().startswith("otpauth:"):
        text = (parse_qs(urlsplit(text).query).get("secret") or [""])[0]
    text = re.sub(r"[\s-]", "", text).upper().rstrip("=")
    return text if re.fullmatch(r"[A-Z2-7]{10,}", text) else ""


def look(driver, tried=False):
    """What the page shows. A page that is just loading shows nothing yet."""
    try:
        got = driver.execute_script(CODE_JS, tried)
    except Exception:
        got = None
    return got if isinstance(got, dict) and "ask" in got else {
        "n": 0, "len": 0, "ask": False, "password": False, "sent": "", "fresh": True, "ready": False}


def after_password(driver, limit=20, settle=SETTLE, sleep=time.sleep):
    """Wait until the login form is answered. Returns look() of the code page, or
    None when there is none (signed in, or still on the login form)."""
    end, gone = time.monotonic() + limit, None
    while time.monotonic() < end:
        now = look(driver)
        if now["ask"]:
            return now
        if now["password"] or not now["ready"]:
            gone = None
        elif gone is None:
            gone = time.monotonic()
        elif time.monotonic() - gone >= settle:
            return None
        sleep(.3)
    return None


def type_code(driver, n, code):
    """Type into the field, or one digit per box."""
    for i, part in enumerate(code if n >= 4 else [code]):
        if i < max(n, 1):
            box = driver.find_element("css selector", '[data-qa-code="%d"]' % i)
            box.clear()
            box.send_keys(part)


def beside_password(driver, codes):
    """Some login forms have the code field next to the password: fill it in."""
    if codes.secret or codes.sms:
        now = look(driver)
        if now["n"] and now["password"]:
            import engine as E
            type_code(driver, now["n"], E._totp(codes.secret) if codes.secret else codes.sms)


def pass_code(driver, codes, now, cb=None, should_stop=None, sleep=time.sleep):
    """Get past the code page that after_password() returned. A refused code is
    tried once more with the next one: many sites take each code only once."""
    import engine as E
    from selenium.common.exceptions import WebDriverException
    cb, should_stop = cb or (lambda *a, **k: None), should_stop or (lambda: False)
    kind, secret = codes.kind(now["sent"]), codes.secret
    used = _last.get(secret, 0) if secret in _once else 0
    for _attempt in range(2 if kind == "app" else 1):
        if kind == "app":
            while int(time.time() // STEP) <= used or STEP - time.time() % STEP < 3:
                if should_stop():
                    return
                sleep(.5)
            code, used = E._totp(secret), int(time.time() // STEP)
        else:
            cb("Waiting for the email with the code…" if kind == "email" else "The code comes by SMS: using the fixed one…", "dim")
            code = codes.from_mail(now["len"], should_stop) if kind == "email" else codes.sms
            if not code:
                return
        cb("Typing the verification code…", "dim")
        now = look(driver, True)
        if not now["ask"]:
            return
        again = kind == "app" and _last.get(secret) == used
        if kind == "app":
            _last[secret] = used
        try:
            type_code(driver, now["n"], code)
            sleep(1)                                # many pages send it by themselves
            if look(driver)["ask"]:
                button = driver.find_elements("css selector", "[data-qa-code-send]")
                if button:
                    E._login_click(driver, button[0])
                else:
                    driver.find_element("css selector", "[data-qa-code]").send_keys("\n")
        except WebDriverException:                  # the page moved on meanwhile: see where it went
            driver.current_url                      # raises when the browser itself is gone
        end, passed = time.monotonic() + ANSWER, 0
        while time.monotonic() < end and passed < 2 and not should_stop():
            sleep(.3)
            now = look(driver)
            if now["ask"] and now["fresh"]:         # the page came back and asks again
                break
            passed = passed + 1 if now["ready"] and not now["ask"] else 0
        if passed >= 2 or should_stop():
            return
        if again:                                   # from now on, wait for a new code at once
            _once.add(secret)
    raise CodeProblem("refused")
