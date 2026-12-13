"""store.py — local credential persistence.

At rest, the credential blob is encrypted with **Windows DPAPI** (per-user,
machine-bound) when available, so API keys / Azure PAT / Gmail app password are
NOT recoverable by simply reading the file. On non-Windows, or if DPAPI is
unavailable, it falls back to **Fernet symmetric encryption** (AES-128-CBC +
HMAC, via the `cryptography` package already used elsewhere in this app) keyed
by a random, locally-generated key file with restrictive permissions — a real
encryption fallback, not the plain base64 "obfuscation" this used previously
(base64 is trivially reversible by anyone who can read the file; it provided
no confidentiality at all). Base64 is now only used as a last-resort fallback
if `cryptography` itself is unavailable, and legacy base64 files are still
read transparently and upgraded on the next save.

All DPAPI/Fernet access is lazy and fully guarded, so importing this module
never fails on a non-Windows host and any crypto error degrades gracefully.
"""
import os, json, base64, ctypes, stat
import ctypes.wintypes as wintypes

try:
    import diag_log as _diag
except Exception:
    _diag = None

try:
    import secure_store_mobile as _mobile
except Exception:
    _mobile = None

# Persistent app-data dir. MUST go through platform_caps.app_data_dir():
# a bare expanduser("~") is not writable on Android, so this file silently
# failed to save there (see that helper for the full bug-class writeup).
import platform_caps as _pc_dir
CRED_DIR  = _pc_dir.app_data_dir()
_DEFAULT_FILE = os.path.join(CRED_DIR, "creds.dat")
# Active credential file. Switched to a per-user file via set_user() so different
# signed-in accounts on the same device don't share keys / PAT / prefs.
CRED_FILE = _DEFAULT_FILE

import re as _re


def set_user(user_id):
    """Point load()/save() at a per-user credential file. Pass None/'' for the
    shared default file (before sign-in, or when auth is unconfigured)."""
    global CRED_FILE
    uid = (str(user_id).strip() if user_id else "")
    if uid:
        safe = _re.sub(r"[^A-Za-z0-9._-]", "_", uid)[:80]
        CRED_FILE = os.path.join(CRED_DIR, f"creds_{safe}.dat")
    else:
        CRED_FILE = _DEFAULT_FILE
    # Mobile (see secure_store_mobile.py): keep the OS-keychain-backed store
    # in sync with the same per-user split, so multiple signed-in accounts on
    # one device never share credentials there either. No-op on desktop —
    # _mobile.set_user() only does anything once secure_store_mobile.init()
    # has actually run, which only happens when platform_caps.is_mobile().
    if _mobile is not None:
        try:
            _mobile.set_user(uid)
        except Exception:
            pass
    return CRED_FILE

_DPAPI_MAGIC = b"DPAPI1\n"   # marks a DPAPI-encrypted file (vs legacy base64)


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_ok():
    return os.name == "nt" and hasattr(ctypes, "windll")


_CRYPT = {}
def _crypt_fn(name):
    """Return a properly-typed crypt32 function (argtypes set so 64-bit pointers
    aren't truncated). Windows only — callers must gate on _dpapi_ok()."""
    if name not in _CRYPT:
        fn = getattr(ctypes.windll.crypt32, name)
        fn.restype = wintypes.BOOL
        fn.argtypes = [ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR,
                       ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p,
                       wintypes.DWORD, ctypes.POINTER(_DATA_BLOB)]
        _CRYPT[name] = fn
    return _CRYPT[name]


def _dpapi(name, data):
    inb = _DATA_BLOB(len(data),
                     ctypes.cast(ctypes.create_string_buffer(data, len(data)),
                                 ctypes.POINTER(ctypes.c_char)))
    outb = _DATA_BLOB()
    # CRYPTPROTECT_LOCAL_MACHINE is NOT set -> per-user protection.
    if not _crypt_fn(name)(ctypes.byref(inb), None, None, None, None, 0,
                           ctypes.byref(outb)):
        raise OSError(f"{name} failed")
    try:
        return ctypes.string_at(ctypes.cast(outb.pbData, ctypes.c_void_p), outb.cbData)
    finally:
        try:
            ctypes.windll.kernel32.LocalFree(ctypes.cast(outb.pbData, ctypes.c_void_p))
        except Exception:
            pass


_FERNET_MAGIC = b"FERN1\n"    # marks a Fernet-encrypted file (non-Windows fallback)
_KEY_FILE = os.path.join(CRED_DIR, ".store_key")


def _fernet_key():
    """Load (or create) a random local key for the Fernet fallback. Stored
    separately from the ciphertext file, with owner-only permissions where the
    platform supports it, so reading the credentials file alone isn't enough
    to decrypt it — an attacker needs both files.

    SECURITY: the loaded key is validated (not just checked for non-empty)
    before being trusted. A key file that exists but is corrupt/truncated/
    tampered-with would otherwise make `Fernet(key)` raise inside _encrypt(),
    which previously fell through silently to the base64 "fallback" — writing
    every credential from that point on in effectively plaintext, with no
    warning. Validating here means a bad key file is treated as ABSENT (we
    regenerate a fresh one) rather than as a reason to quietly disable
    encryption."""
    from cryptography.fernet import Fernet
    os.makedirs(CRED_DIR, exist_ok=True)
    try:
        with open(_KEY_FILE, "rb") as f:
            key = f.read().strip()
        if key:
            Fernet(key)   # raises if not a valid Fernet key — don't trust it silently
            return key
    except Exception:
        pass
    key = Fernet.generate_key()
    fd = os.open(_KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_BINARY, 0o600)
    try:
        os.write(fd, key)
    finally:
        os.close(fd)
    try:
        os.chmod(_KEY_FILE, stat.S_IRUSR | stat.S_IWUSR)   # 0600, best-effort
    except Exception:
        pass
    return key


def _fernet_ok():
    try:
        import cryptography.fernet  # noqa: F401
        return True
    except Exception:
        return False


_used_insecure_fallback = False   # set True the first time a save() falls through
                                   # to plain base64 — see used_insecure_fallback()


def used_insecure_fallback():
    """True once this process tried to save credentials with no DPAPI/Fernet
    backend; the save was refused (nothing written unencrypted). Callers (main.py)
    can poll this after a save/load to surface a one-time warning to the
    user; store.py itself stays UI-agnostic and never shows anything."""
    return _used_insecure_fallback


def _encrypt(plain):
    if _dpapi_ok():
        try:
            return _DPAPI_MAGIC + _dpapi("CryptProtectData", plain)
        except Exception as ex:
            if _diag: _diag.log("store._encrypt.dpapi", ex)
    if _fernet_ok():
        try:
            from cryptography.fernet import Fernet
            return _FERNET_MAGIC + Fernet(_fernet_key()).encrypt(plain)
        except Exception as ex:
            if _diag: _diag.log("store._encrypt.fernet", ex)
    # SECURITY: never write new credentials as plain base64 (it is not
    # encryption). Refuse the save instead; legacy base64 files can still be
    # READ by _decrypt so an old install migrates on the next good save.
    global _used_insecure_fallback
    _used_insecure_fallback = True
    if _diag:
        _diag.log_warn("store._encrypt",
                        "DPAPI and Fernet both unavailable — credentials NOT "
                        "saved (refusing unencrypted base64).")
    raise RuntimeError("No encryption backend available for the credential store")


# Windows opens os.open() files in TEXT mode unless O_BINARY is passed, which
# turns every "\n" byte into "\r\n" on write. v4.1.7/v4.1.8 saved the
# credential file that way, so the encrypted blob no longer decrypted and the
# app read it as EMPTY (lost saved logins, keys, PAT...). Always write binary.
_O_BINARY = getattr(os, "O_BINARY", 0)


def _undo_text_mode(raw):
    """Repair a file written by the text-mode bug above. Text mode only ever
    inserts a "\r" before each "\n", so replacing every "\r\n" with "\n" is
    an exact inverse. Only used when the magic header shows the damage."""
    for magic in (_DPAPI_MAGIC, _FERNET_MAGIC):
        if raw.startswith(magic[:-1] + b"\r\n"):
            return raw.replace(b"\r\n", b"\n")
    return raw


def _decrypt(raw):
    raw = _undo_text_mode(raw)
    if raw.startswith(_DPAPI_MAGIC):
        return _dpapi("CryptUnprotectData", raw[len(_DPAPI_MAGIC):])
    if raw.startswith(_FERNET_MAGIC):
        from cryptography.fernet import Fernet
        return Fernet(_fernet_key()).decrypt(raw[len(_FERNET_MAGIC):])
    return base64.b64decode(raw)              # legacy base64 file


def _load_from_file():
    """The original DPAPI/Fernet/base64 file-based read. Split out from
    load() so secure_store_mobile.py can read the legacy file directly (to
    migrate it) without re-entering load()'s own mobile-first dispatch."""
    try:
        with open(CRED_FILE, "rb") as f:
            d = json.loads(_decrypt(f.read()).decode("utf-8"))
    except Exception:
        d = {}
    d.setdefault("keys", {})
    d.setdefault("models", {})
    d.setdefault("pat", "")
    d.setdefault("gmail", "")
    # Tracker backend selection + its per-backend credential keys. Defaults to
    # "azure", so a creds file written before the backend switch existed keeps
    # behaving exactly as it did (see backend_setup.defaults).
    try:
        import backend_setup
        backend_setup.defaults(d)
    except Exception:
        d.setdefault("backend", "azure")
    return d


def load():
    # Mobile: prefer the OS-keychain-backed store (secure_store_mobile.py)
    # once its async bootstrap has landed. Returns None before that (first
    # launch, or the brief window right after a set_user() switch) — fall
    # through to the file path exactly like before; the caller (main.py)
    # gets a refresh callback once the real value arrives. Desktop never
    # takes this branch: _mobile.load() only returns non-None once
    # secure_store_mobile.init() ran, which only happens when
    # platform_caps.is_mobile().
    if _mobile is not None:
        try:
            cached = _mobile.load()
        except Exception:
            cached = None
        if cached is not None:
            d = dict(cached)
            d.setdefault("keys", {})
            d.setdefault("models", {})
            d.setdefault("pat", "")
            d.setdefault("gmail", "")
            try:
                import backend_setup
                backend_setup.defaults(d)
            except Exception:
                d.setdefault("backend", "azure")
            return d
    return _load_from_file()


def save(d, intentional=False):
    # Mobile: write-through the in-memory cache immediately and dispatch the
    # real OS-keychain write in the background (see secure_store_mobile.py
    # for why this can never block). Returns True/False the same as the file
    # path so callers don't need to know which backend is active.
    if _mobile is not None:
        try:
            if _mobile.save(d, intentional=intentional):
                return True
        except Exception:
            pass
        # MOBILE: do NOT fall through to the file below. On the mobile build
        # _encrypt() has neither DPAPI (Windows-only) nor Fernet (cryptography
        # is excluded from the APK), so that path writes credentials in
        # effectively PLAINTEXT base64 — confirmed live in diagnostics.log
        # ("DPAPI and Fernet both unavailable"). The only writes that reach
        # here are the handful fired before the vault's async bootstrap lands;
        # skipping them is strictly better than leaving secrets in the clear,
        # since the vault is write-through and captures the next save.
        try:
            import platform_caps as _pc_save
            if _pc_save.is_mobile():
                return False
        except Exception:
            pass
    try:
        os.makedirs(CRED_DIR, exist_ok=True)
        blob = _encrypt(json.dumps(d).encode("utf-8"))
        # Owner-only (0600) from creation, then swap in atomically, so the
        # file is never briefly world-readable under a permissive umask.
        tmp = CRED_FILE + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_BINARY, 0o600)
        try:
            os.write(fd, blob)
        finally:
            os.close(fd)
        try:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        except Exception:
            pass
        os.replace(tmp, CRED_FILE)
        return True
    except Exception:
        return False
