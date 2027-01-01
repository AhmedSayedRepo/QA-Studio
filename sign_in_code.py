"""The verification code after the password (two-factor sign-in).

One page script finds the code field, so that Explore, inspection, replay and the
generated Selenium, Playwright and Cypress projects all see the same page the
same way. It marks what it found: data-qa-code="0", "1", ... on the field (or on
one box per digit) and data-qa-code-send on the button.

Only codes of an authenticator app can be typed (RFC 6238, from OTP_SECRET). A
code that the site sends by email or SMS is recognised, never guessed.
"""
from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, urlsplit

# function(document, tried) -> {n, ask, password, sent, fresh, ready}
#   n         code inputs found (4-8 = one box per digit)
#   ask       the page does nothing but ask for a code
#   password  a login password field is shown
#   sent      the page says that it sent the code in a message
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
  var SENT = /(\bsent\b|texted|e-?mailed|أرسلنا|أرسل|تم إرسال|envoy|enviad|enviamos|gesendet|geschickt|g.nder|verzonden|gestuurd)[^.\n]{0,90}(e-?mail|inbox|sms|text message|phone|mobile|number|@|\*\*|••|بريد|رسالة|هاتف|جوال|موبايل|رقم|t.l.phone|correo|tel.fono|handy|telefon|eposta|e-posta|telefoon)|check your (e-?mail|inbox|phone|messages)|(e-?mail|sms|text message)[^.\n]{0,60}(\bsent\b|gönderildi|gesendet|verzonden)|(بريدك|هاتفك|جوالك)[^.\n]{0,40}(رمز|كود)/i;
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
  return { n: codes.length, ask: codes.length > 0 && others === 0, password: password,
           sent: SENT.test(text) && !APP.test(text), fresh: !win.__qaCodeTried, ready: doc.readyState === 'complete' };
}"""
CODE_JS = "return (" + CODE_FN + ")(document, arguments[0]);"

STEP = 30           # seconds a code is valid
SETTLE = 3          # how long the code page may take to follow the login form
ANSWER = 10         # how long the site may take to accept a code
_last = {}          # secret -> the 30 seconds whose code was typed last
_once = set()       # secrets of sites that take each code only once


class CodeProblem(Exception):
    """Why the code step wasn't passed. why: need | message | refused."""
    TEXT = {
        "need": "the site asks for a verification code. Fill in \"Authenticator secret\" (or OTP_SECRET in the project's .env)",
        "message": "the site sent the verification code by email or SMS. Only codes of an authenticator app are supported",
        "refused": "the site didn't accept the verification code. Check the authenticator secret and that this computer's clock is right",
    }

    def __init__(self, why):
        super().__init__(self.TEXT[why])
        self.why = why


def generated_text(why):
    """The same reason, for the log of a generated project."""
    return ("Sign-in: " + CodeProblem.TEXT[why]).replace("the authenticator secret", "OTP_SECRET").replace('"', "'") + "."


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
        "n": 0, "ask": False, "password": False, "sent": False, "fresh": True, "ready": False}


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


def beside_password(driver, secret):
    """Some login forms have the code field next to the password: fill it in."""
    if clean_secret(secret):
        now = look(driver)
        if now["n"] and now["password"]:
            import engine as E
            type_code(driver, now["n"], E._totp(clean_secret(secret)))


def pass_code(driver, secret, now, cb=None, should_stop=None, sleep=time.sleep):
    """Get past the code page that after_password() returned. A refused code is
    tried once more with the next one: many sites take each code only once."""
    import engine as E
    cb, should_stop = cb or (lambda *a, **k: None), should_stop or (lambda: False)
    if now["sent"]:
        raise CodeProblem("message")
    if not clean_secret(secret):
        raise CodeProblem("need")
    secret = clean_secret(secret)
    used = _last.get(secret, 0) if secret in _once else 0
    for _attempt in range(2):
        while int(time.time() // STEP) <= used or STEP - time.time() % STEP < 3:
            if should_stop():
                return
            sleep(.5)
        cb("Typing the authenticator code…", "dim")
        used = int(time.time() // STEP)
        now = look(driver, True)
        if not now["ask"]:
            return
        again, _last[secret] = _last.get(secret) == used, used
        type_code(driver, now["n"], E._totp(secret))
        sleep(1)                                    # many pages send it by themselves
        if look(driver)["ask"]:
            button = driver.find_elements("css selector", "[data-qa-code-send]")
            if button:
                E._login_click(driver, button[0])
            else:
                driver.find_element("css selector", "[data-qa-code]").send_keys("\n")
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
