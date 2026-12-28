"""The Android app's self-update, apart from its screens.

The newer APK downloads by itself. It is installed when the person presses
Update, or by itself when they leave the app and nothing would be lost
(flet_open_file hands it to Android's PackageInstaller). Android 12+ then
replaces the app without asking; Android closes it to do so, and after a
pressed update a notification offers to open it again.

No Flet in here, so it can be tested on its own.
"""
import os
import time

import requests

FILE_NAME = "qa-studio.apk"

# QAStudio attributes that are True while work a restart would lose is running.
BUSY_FLAGS = ("_run_active", "_auto_running", "_remote_run_active", "_perf_running",
              "_perf_tok_running", "_reg_busy", "_cp_busy", "_st_busy",
              "_tm_ct_busy", "_tm_report_busy")

# A share sheet, file picker or browser also hides the app. Replacing the app
# then would cut off what the person went there to do.
AWAY_SECONDS = 600
_left_at = None


def left_for_another_app():
    """Call when the app itself sends the person to another app."""
    global _left_at
    _left_at = time.monotonic()


def apk_path():
    return os.path.join(os.environ.get("FLET_APP_STORAGE_DATA") or "/tmp", FILE_NAME)


def _marker(path):
    return path + ".version"


def cached_version(path):
    """Version of the complete APK kept at `path`, or None."""
    try:
        if not os.path.exists(path):
            return None
        with open(_marker(path), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def forget(path):
    for p in (_marker(path), path, path + ".part"):
        try:
            os.remove(p)
        except OSError:
            pass


def download(url, path, version, progress=None):
    """Fetch the APK to `path`, unless that version is already there. Only a
    complete file is ever left under the final name. `progress(done, total)`."""
    if cached_version(path) == version:
        return path
    forget(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    part = path + ".part"
    with requests.get(url, stream=True, timeout=90,
                      headers={"Accept": "application/octet-stream"}) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        done = 0
        with open(part, "wb") as f:
            for chunk in r.iter_content(chunk_size=131072):
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    if total and done != total:
        os.remove(part)
        raise IOError("download stopped early (%d of %d bytes)" % (done, total))
    os.replace(part, path)
    with open(_marker(path), "w", encoding="utf-8") as f:
        f.write(version)
    return path


def nothing_at_stake(app, signed_in, own_dialogs=0):
    """May the app be replaced now, without anyone having pressed Update?"""
    if not signed_in:
        return False
    if any(getattr(app, flag, False) for flag in BUSY_FLAGS):
        return False
    # An open dialog is something half done.
    if int(getattr(app, "_dialog_depth", 0) or 0) > own_dialogs:
        return False
    # Settings, and Setup before it connects, hold what is being typed (a
    # token copied from another app, for one).
    screen = getattr(app, "active", "")
    if screen == "settings" or (screen == "setup" and not getattr(app, "connected", False)):
        return False
    if _left_at is not None and time.monotonic() - _left_at < AWAY_SECONDS:
        return False
    return True


class Update:
    """One newer APK and how far it got.

    step: "idle", "downloading", "ready", "installing", "asked" or "failed".
    """

    def __init__(self, url, version, path=None):
        self.url = url
        self.version = version
        self.path = path or apk_path()
        self.step = "idle"
        self.wanted = False       # Update was pressed: install once it can
        self.needs_allow = False  # waiting on "install unknown apps"
        self.asks = False         # this phone asks every time: never try unseen
        self.hidden = False       # the app is not on screen

    def may_install_unseen(self, app, signed_in, own_dialogs=0):
        return (self.step == "ready" and self.hidden and not self.asks
                and not self.wanted
                and nothing_at_stake(app, signed_in, own_dialogs))


nothing_at_stake = lambda app, signed_in, own_dialogs=0: True  # CI ONLY
