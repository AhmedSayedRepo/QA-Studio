"""installer.py — QA Studio graphical installer (modern web UI).

Minimal dependencies: the install logic uses only Python's standard library
(http.server, subprocess) so it runs BEFORE `pip install`. The UI is a small
localhost web app rendered in a NATIVE desktop window via pywebview (pre-installed
by install.bat). If pywebview isn't available it falls back to a chromeless
Edge/Chrome `--app` window, and finally to the default browser. Live install
progress streams over Server-Sent Events.

Run:  python installer.py
"""
# Copyright © 2026 Ahmed Sayed. All rights reserved.
# QA Studio is proprietary software; see the LICENSE file. No part of this source
# may be used, copied, modified, or distributed without prior written permission.

import os
import re
import sys
import tempfile
import json
import time
import queue
import socket
import threading
import subprocess
import webbrowser
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_NAME = "QA Studio"
APP_VER  = "v1.4"
HERE = os.path.dirname(os.path.abspath(__file__))
REQ_FILE = os.path.join(HERE, "requirements.txt")
MAIN_PY  = os.path.join(HERE, "main.py")
ICON_ICO = os.path.join(HERE, "app.ico")

# ── Brand palette (matches theme.py / the app + emails) ───────────────────────
PALETTE = {
    "paper": "#F4F3F8", "card": "#FFFFFF", "tint": "#FAFAFC",
    "ink": "#1B1A22", "ink2": "#6B6975", "ink3": "#9C9AA6",
    "line": "#E7E6EE", "line2": "#F0EFF5",
    "violet": "#3A57D6", "violetH": "#2C44BE", "violetInk": "#2940C2",
    "violetSoft": "#E7ECFF", "grad1": "#1C80E0", "grad2": "#6A33A8",
    "green": "#1F8A52", "greenSoft": "#E7F4ED",
    "red": "#D6414A", "amber": "#AB780C",
}


def _logo_data_uri(names=("qa-logo-full.png", "qa-logo.png", "app.png")):
    for name in names:
        p = os.path.join(HERE, name)
        if os.path.exists(p):
            try:
                with open(p, "rb") as f:
                    b = base64.b64encode(f.read()).decode("ascii")
                return f"data:image/png;base64,{b}"
            except Exception:
                pass
    return ""


# ── Event bus (worker → browser via SSE), with replay buffer ──────────────────
_EVENTS = []
_COND = threading.Condition()
_STATE = {"started": False, "finished": False, "ok": False, "shortcut": True}


def emit(ev):
    with _COND:
        _EVENTS.append(ev)
        _COND.notify_all()


# ── Install worker ────────────────────────────────────────────────────────────
def _run(cmd, lo, hi, progress, keep=None):
    """Stream a subprocess to the log; nudge progress between lo..hi.
    `keep` (a list) collects every output line, for the failure message."""
    nice = " ".join(os.path.basename(c) if i == 0 else c for i, c in enumerate(cmd))
    emit({"type": "log", "tone": "dim", "msg": "> " + nice})
    cur = lo
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True,
                                creationflags=flags)
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            if keep is not None:
                keep.append(line)
            low = line.lower()
            tone = "dim"
            if "error" in low or "failed" in low:
                tone = "err"
            elif "warning" in low or "not on path" in low:
                tone = "warn"
            elif "successfully installed" in low or "satisfied" in low:
                tone = "ok"
            emit({"type": "log", "tone": tone, "msg": line})
            if cur < hi:
                cur = min(hi, cur + 0.8)
                emit({"type": "progress", "value": round(cur)})
        proc.wait()
        return proc.returncode
    except Exception as e:
        emit({"type": "log", "tone": "err", "msg": f"ERROR: {e}"})
        return 1


def _make_shortcut(py):
    """Create a Desktop shortcut for QA Studio. Returns (ok, path_or_error).

    The Desktop is resolved with the Windows shell known-folder API
    ([Environment]::GetFolderPath('Desktop')) so it follows OneDrive
    "Known Folder Move" redirection (e.g. %USERPROFILE%\\OneDrive\\Desktop) and
    localized profiles. The old code used os.path.expanduser('~') + '\\Desktop',
    which points at %USERPROFILE%\\Desktop even when the real Desktop lives under
    OneDrive — so the .lnk was written to a folder the user never sees, or the
    save failed outright. That is why shortcuts silently didn't appear.
    """
    if os.name != "nt":
        return False, "not Windows"
    try:
        pythonw = os.path.join(os.path.dirname(py), "pythonw.exe")
        if not os.path.exists(pythonw):
            pythonw = py
        icon = ICON_ICO if os.path.exists(ICON_ICO) else pythonw

        def _q(s):  # escape a value for a single-quoted PowerShell literal
            return str(s).replace("'", "''")

        ps = (
            "$ErrorActionPreference='Stop'; "
            "$desktop=[Environment]::GetFolderPath('Desktop'); "
            "if(-not $desktop -or -not (Test-Path $desktop)){ $desktop=Join-Path $env:USERPROFILE 'Desktop' }; "
            "if(-not (Test-Path $desktop)){ New-Item -ItemType Directory -Force -Path $desktop | Out-Null }; "
            f"$lnk=Join-Path $desktop '{_q(APP_NAME)}.lnk'; "
            "$ws=New-Object -ComObject WScript.Shell; "
            "$s=$ws.CreateShortcut($lnk); "
            f"$s.TargetPath='{_q(pythonw)}'; "
            f"$s.Arguments='\"{_q(MAIN_PY)}\"'; "
            f"$s.WorkingDirectory='{_q(HERE)}'; "
            f"$s.IconLocation='{_q(icon)}'; "
            f"$s.Description='{_q(APP_NAME)} — AI Test Case Generator'; "
            "$s.Save(); "
            "if(Test-Path $lnk){ Write-Output $lnk } else { throw 'shortcut not written' }"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True, text=True, creationflags=0x08000000, check=False)
        out = (r.stdout or "").strip()
        path = out.splitlines()[-1].strip() if out else ""
        if r.returncode == 0 and path:
            emit({"type": "log", "tone": "ok", "msg": f"Desktop shortcut created: {path}"})
            return True, path
        err = (r.stderr or "").strip() or "PowerShell could not create the shortcut."
        emit({"type": "log", "tone": "warn", "msg": f"Could not create desktop shortcut: {err}"})
        return False, err
    except Exception as e:
        emit({"type": "log", "tone": "warn", "msg": f"Shortcut note: {e}"})
        return False, str(e)


def _make_start_menu_shortcut(py):
    """Create a Start-Menu shortcut so QA Studio appears in Windows Search and the
    All-apps list. Windows indexes apps from Start-Menu .lnk files, so a desktop
    shortcut alone is not searchable. Uses the per-user Start Menu Programs folder
    (%AppData%\\Microsoft\\Windows\\Start Menu\\Programs) - no admin needed."""
    if os.name != "nt":
        return False, "not Windows"
    try:
        pythonw = os.path.join(os.path.dirname(py), "pythonw.exe")
        if not os.path.exists(pythonw):
            pythonw = py
        icon = ICON_ICO if os.path.exists(ICON_ICO) else pythonw

        def _q(s):
            return str(s).replace("'", "''")

        ps = (
            "$ErrorActionPreference='Stop'; "
            "$dir=[Environment]::GetFolderPath('Programs'); "
            "if(-not $dir){ $dir=Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs' }; "
            "if(-not (Test-Path $dir)){ New-Item -ItemType Directory -Force -Path $dir | Out-Null }; "
            f"$lnk=Join-Path $dir '{_q(APP_NAME)}.lnk'; "
            "$ws=New-Object -ComObject WScript.Shell; "
            "$s=$ws.CreateShortcut($lnk); "
            f"$s.TargetPath='{_q(pythonw)}'; "
            f"$s.Arguments='\"{_q(MAIN_PY)}\"'; "
            f"$s.WorkingDirectory='{_q(HERE)}'; "
            f"$s.IconLocation='{_q(icon)}'; "
            f"$s.Description='{_q(APP_NAME)} — AI Test Case Generator'; "
            "$s.Save(); "
            "if(Test-Path $lnk){ Write-Output $lnk } else { throw 'shortcut not written' }"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True, text=True, creationflags=0x08000000, check=False)
        out = (r.stdout or "").strip()
        path = out.splitlines()[-1].strip() if out else ""
        if r.returncode == 0 and path:
            emit({"type": "log", "tone": "ok", "msg": f"Start-Menu shortcut created: {path}"})
            return True, path
        err = (r.stderr or "").strip() or "PowerShell could not create the Start-Menu shortcut."
        emit({"type": "log", "tone": "warn", "msg": f"Could not create Start-Menu shortcut: {err}"})
        return False, err
    except Exception as e:
        emit({"type": "log", "tone": "warn", "msg": f"Start-Menu shortcut note: {e}"})
        return False, str(e)


def _read_version():
    try:
        with open(os.path.join(HERE, "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or APP_VER
    except Exception:
        return APP_VER


def _register_uninstall(py):
    """Register QA Studio in Windows 'Installed apps' (Settings > Apps) by writing
    a per-user Uninstall key under HKCU — no admin rights needed. The entry points
    at uninstall.py (shipped alongside this file). Idempotent: re-running an install
    just refreshes the values. Without this key Windows has no record of the app, so
    it never appears in the Installed-apps list."""
    if os.name != "nt":
        return False
    try:
        import winreg
        pythonw = os.path.join(os.path.dirname(py), "pythonw.exe")
        if not os.path.exists(pythonw):
            pythonw = py
        uninstaller = os.path.join(HERE, "uninstall.py")
        icon = ICON_ICO if os.path.exists(ICON_ICO) else pythonw
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\QAStudio"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
            def _s(name, val):
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, str(val))

            def _d(name, val):
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(val))

            _s("DisplayName", APP_NAME)
            _s("DisplayVersion", _read_version())
            _s("DisplayIcon", icon)
            _s("Publisher", APP_NAME)
            _s("InstallLocation", HERE)
            _s("UninstallString", f'"{pythonw}" "{uninstaller}"')
            _s("QuietUninstallString", f'"{pythonw}" "{uninstaller}" /quiet')
            _d("NoModify", 1)
            _d("NoRepair", 1)
        emit({"type": "log", "tone": "ok", "msg": "Registered in Windows 'Installed apps'."})
        return True
    except Exception as e:
        emit({"type": "log", "tone": "warn", "msg": f"Could not register in Installed apps: {e}"})
        return False


_WANT_PY = (3, 12)     # QA Studio is built and tested on Python 3.12
_NET_HINTS = ("could not fetch url", "connectionerror", "connection error", "read timed out", "proxyerror",
              "sslerror", "ssl:", "certificate verify failed", "temporary failure in name resolution",
              "getaddrinfo failed", "max retries exceeded", "network is unreachable", "connection reset")
_BUILD_HINTS = ("microsoft visual c++", "failed building wheel", "failed to build", "error: subprocess-exited-with-error",
                "metadata-generation-failed", "no matching distribution found", "could not find a version that satisfies")


def _pip_failure(lines):
    """A short, specific failure message from pip's output (the real reason
    instead of a generic 'check your internet')."""
    low = [l.lower() for l in lines]
    ver = "%d.%d" % sys.version_info[:2]
    pkg = ""
    for l in lines:
        m = re.search(r"(?:Failed (?:to )?build(?:ing wheel for)?|No matching distribution found for|"
                      r"satisfies the requirement)\s+([A-Za-z0-9_.\-]+)", l)
        if m:
            pkg = m.group(1).rstrip(".")
            break
    errors = [l.strip() for l in lines if l.strip().lower().startswith("error")]
    first = errors[0] if errors else (lines[-1].strip() if lines else "no output")
    locked = [l for l in lines if "could not restore" in l.lower() or "winerror 32" in l.lower()]
    if locked:
        return ("A package this installer window is using couldn't be replaced (its files are open): %s — "
                "close this window, download install.bat again and run it." % locked[0].strip()[:200])
    net = [lines[i].strip() for i, l in enumerate(low) if any(h in l for h in _NET_HINTS)]
    if net:
        return ("pip couldn't download the packages (network, proxy or firewall): %s — check the connection "
                "or proxy, then Retry." % net[-1][:220])
    if any(h in l for l in low for h in _BUILD_HINTS):
        what = ("'%s'" % pkg) if pkg else "a package"
        if sys.version_info[:2] != _WANT_PY:
            return ("%s can't be installed on Python %s (no ready-made build for it). QA Studio needs "
                    "Python 3.12: install it from python.org (tick 'Add Python to PATH'), then run install.bat "
                    "again." % (what, ver))
        return "%s failed to install: %s" % (what, first[:220])
    return "Installing the packages failed: %s" % first[:240]


def _save_pip_log(lines):
    try:
        path = os.path.join(tempfile.gettempdir(), "qastudio_install_pip.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return path
    except Exception:
        return ""


def _work():
    py = sys.executable

    emit({"type": "status", "title": "Installing\u2026",
          "desc": "Setting up QA Studio. You can watch progress below \u2014 this only takes a moment."})
    emit({"type": "step", "i": 0, "state": "active", "meta": "running"})
    emit({"type": "progress", "value": 10})
    ver = "%d.%d.%d" % sys.version_info[:3]
    if sys.version_info[:2] == _WANT_PY:
        emit({"type": "log", "tone": "ok", "msg": "Python %s (%s)" % (ver, py)})
    else:
        emit({"type": "log", "tone": "warn",
              "msg": "Python %s found (%s) — QA Studio is built for Python 3.12; some packages may not "
                     "install on %d.%d. If this fails, install Python 3.12 and run install.bat again."
                     % (ver, py, sys.version_info[0], sys.version_info[1])})
    _run([py, "-m", "pip", "install", "--upgrade", "pip"], 10, 22, None)

    emit({"type": "step", "i": 0, "state": "done", "meta": "done"})
    emit({"type": "step", "i": 1, "state": "active", "meta": "working"})
    emit({"type": "progress", "value": 30})
    out = []
    code = _run([py, "-m", "pip", "install", "-r", REQ_FILE], 30, 88, None, keep=out)
    if code != 0:
        emit({"type": "step", "i": 1, "state": "error", "meta": "failed"})
        log_path = _save_pip_log(out)
        if log_path:
            emit({"type": "log", "tone": "err", "msg": "Full pip output saved to " + log_path})
        emit({"type": "fail", "msg": _pip_failure(out) + (" (details: %s)" % log_path if log_path else "")})
        _STATE["finished"] = True
        return

    emit({"type": "step", "i": 1, "state": "done", "meta": "done"})
    emit({"type": "step", "i": 2, "state": "active", "meta": "working"})
    emit({"type": "progress", "value": 94})
    want_shortcut = _STATE.get("shortcut", True)
    if want_shortcut:
        ok, _info = _make_shortcut(py)
        if ok:
            emit({"type": "step", "i": 2, "state": "done", "meta": "done"})
            sc_state = "ok"
        else:
            emit({"type": "step", "i": 2, "state": "error", "meta": "not created"})
            sc_state = "failed"
    else:
        emit({"type": "log", "tone": "dim", "msg": "Desktop shortcut skipped (option unchecked)."})
        emit({"type": "step", "i": 2, "state": "done", "meta": "skipped"})
        sc_state = "skipped"

    # Always add a Start-Menu shortcut (independent of the desktop option) so QA
    # Studio is findable in Windows Search / All apps.
    _make_start_menu_shortcut(py)

    emit({"type": "progress", "value": 97})
    _register_uninstall(py)

    emit({"type": "progress", "value": 100})
    emit({"type": "done", "shortcut": sc_state})
    _STATE["finished"] = True
    _STATE["ok"] = True


def _kill_existing_app():
    """Terminate any already-running QA Studio instances (python/pythonw running
    this folder's main.py) before launching a fresh one — so the user never ends
    up with stacked windows or orphaned processes. Never kills this installer.
    Windows-focused; best-effort and silent on failure."""
    if os.name != "nt":
        # POSIX: match on the main.py path via pkill, excluding our own PID.
        try:
            subprocess.run(["pkill", "-f", MAIN_PY], check=False)
        except Exception:
            pass
        return
    me = os.getpid()
    target = os.path.basename(MAIN_PY).lower()        # main.py
    folder = os.path.dirname(MAIN_PY).lower()         # this install folder
    flags = 0x08000000  # CREATE_NO_WINDOW
    try:
        # Query python/pythonw processes with their command lines via WMIC.
        out = subprocess.run(
            ["wmic", "process", "where",
             "name='python.exe' or name='pythonw.exe'",
             "get", "ProcessId,CommandLine", "/format:list"],
            capture_output=True, text=True, creationflags=flags, timeout=15).stdout
    except Exception:
        out = ""
    if not out.strip():
        # WMIC is removed on newer Windows 11 — fall back to PowerShell/CIM.
        try:
            ps = ("Get-CimInstance Win32_Process -Filter "
                  "\"Name='python.exe' or Name='pythonw.exe'\" | "
                  "ForEach-Object { 'CommandLine='+$_.CommandLine; "
                  "'ProcessId='+$_.ProcessId; '' }")
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, text=True, creationflags=flags, timeout=20).stdout
        except Exception:
            out = ""
    # Parse blank-line-separated blocks; field order within a block isn't
    # guaranteed, so collect both then decide at the block boundary.
    blocks = []
    cur = {}
    for line in out.splitlines():
        line = line.strip()
        if not line:
            if cur:
                blocks.append(cur); cur = {}
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            cur[k.strip().lower()] = v.strip()
    if cur:
        blocks.append(cur)
    to_kill = []
    for b in blocks:
        cmd = (b.get("commandline") or "").lower()
        val = (b.get("processid") or "").strip()
        pid = int(val) if val.isdigit() else None
        if pid and pid != me and target in cmd and folder in cmd:
            to_kill.append(pid)
    for p in to_kill:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p)],
                           creationflags=flags, check=False, timeout=10)
        except Exception:
            pass


def _launch_app():
    # Close any old instances first so launch always gives a single fresh window.
    try:
        _kill_existing_app()
    except Exception:
        pass
    try:
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pythonw):
            pythonw = sys.executable
        if os.name == "nt":
            # DETACHED_PROCESS (0x8) + CREATE_NEW_PROCESS_GROUP (0x200) so the new
            # app is NOT a child of the installer — otherwise the installer's own
            # shutdown/exit would take the freshly-launched window down with it.
            # (CREATE_NO_WINDOW is intentionally omitted: it's mutually exclusive
            # with DETACHED_PROCESS, and pythonw.exe has no console anyway.)
            DETACHED = 0x00000008
            NEW_GROUP = 0x00000200
            subprocess.Popen([pythonw, MAIN_PY], cwd=HERE,
                             creationflags=DETACHED | NEW_GROUP,
                             close_fds=True)
        else:
            # POSIX: start a new session so it survives the installer exiting.
            subprocess.Popen([pythonw, MAIN_PY], cwd=HERE,
                             start_new_session=True, close_fds=True)
    except Exception:
        pass


# ── HTML UI ───────────────────────────────────────────────────────────────────
def _page():
    P = PALETTE
    logo = _logo_data_uri()
    logo_html = ("<img src='" + logo + "' alt='QA Studio' style='height:84px;display:block'/>"
                 if logo else
                 "<div style='font:800 26px Segoe UI;color:" + P["violetInk"] + "'>QA STUDIO</div>")
    html = _PAGE_TMPL
    for k, v in P.items():
        html = html.replace("__" + k.upper() + "__", v)
    html = html.replace("__LOGO__", logo_html)
    html = html.replace("__FAVICON__", _logo_data_uri(("app.png", "qa-logo.png")) or logo or "")
    html = html.replace("__APP__", APP_NAME)
    return html


_PAGE_TMPL = """<!doctype html><html lang="en"><head>
<meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>__APP__ Setup</title>
<link rel="icon" type="image/png" href="__FAVICON__"/>
<style>
:root{
  --paper:__PAPER__;--card:__CARD__;--tint:__TINT__;
  --ink:__INK__;--ink2:__INK2__;--ink3:__INK3__;
  --line:__LINE__;--line2:__LINE2__;
  --violet:__VIOLET__;--violetH:__VIOLETH__;--violetInk:__VIOLETINK__;
  --violetSoft:__VIOLETSOFT__;--grad1:__GRAD1__;--grad2:__GRAD2__;
  --green:__GREEN__;--greenSoft:__GREENSOFT__;--red:__RED__;--amber:__AMBER__;
  --ui:'Segoe UI Variable','Segoe UI',system-ui,Roboto,sans-serif;
  --mono:'Cascadia Code',Consolas,'JetBrains Mono',monospace;
}
*{box-sizing:border-box}
html,body{margin:0;height:100%}
/* The frameless window IS the card — fill it edge-to-edge with a solid bg so it
   looks clean even where OS-level transparency isn't supported. */
body{background:var(--paper);font-family:var(--ui);color:var(--ink);
  display:flex;flex-direction:column;padding:0;box-sizing:border-box}
.win{position:relative;width:100%;background:var(--paper);overflow:hidden;
  display:flex;flex-direction:column;border-radius:20px}
/* the gradient bar + header double as the window drag handle (frameless) */
.accent{height:4px;background:linear-gradient(90deg,var(--grad1),var(--violet),var(--grad2));
  border-radius:20px 20px 0 0}
.winbar{position:absolute;top:0;left:0;right:0;height:46px;z-index:5}
.wctl{position:absolute;top:11px;right:12px;z-index:9;display:flex;gap:4px}
.wbtn{width:30px;height:30px;border:none;border-radius:9px;background:transparent;color:#9A9CAC;
  cursor:pointer;font-size:15px;line-height:1;display:grid;place-items:center;transition:background .12s,color .12s}
.wbtn:hover{background:rgba(20,16,40,.07);color:#3A3A46}
.wbtn.close:hover{background:#FCE9EA;color:#E0474D}
.head{text-align:center;padding:22px 36px 4px;display:flex;flex-direction:column;align-items:center}
.head .tagline{font-size:13px;font-weight:600;color:var(--ink2);margin-top:10px}
.divider{height:1px;background:var(--line);margin:16px 36px}
.body{padding:0 36px 28px;display:flex;flex-direction:column}
.lead{font-size:17px;font-weight:800;color:var(--ink);margin:0}
.leadsub{font-size:13px;font-weight:500;color:var(--ink2);margin:7px 0 0;line-height:1.55}
.optrow{display:flex;align-items:center;gap:10px;margin:14px 0 0;font-size:13.5px;font-weight:600;color:var(--ink);cursor:pointer;user-select:none}
.optrow input{width:17px;height:17px;accent-color:var(--violet);cursor:pointer;flex:0 0 auto}
.optrow.locked{opacity:.6;cursor:default}
.optrow.locked input{cursor:default}
.steps{margin:16px 0 4px;border:1px solid var(--line);border-radius:16px;background:var(--card);overflow:hidden}
.step{display:flex;align-items:center;gap:13px;padding:13px 16px;border-top:1px solid var(--line2)}
.step:first-child{border-top:0}
.step .dot{width:24px;height:24px;border-radius:50%;flex:0 0 24px;display:grid;place-items:center;
  font-size:13px;font-weight:800}
.step.wait .dot{background:var(--line2);color:var(--ink3)}
.step.active .dot{background:var(--violetSoft);color:var(--violetInk)}
.step.done .dot{background:var(--greenSoft);color:var(--green)}
.step.error .dot{background:#FBE7E8;color:var(--red)}
.step .stext{font-size:13.5px;font-weight:600;color:var(--ink)}
.step.wait .stext{color:var(--ink3);font-weight:500}
.step .smeta{margin-left:auto;font-family:var(--mono);font-size:11px;font-weight:600;color:var(--ink3)}
.step.active .smeta{color:var(--violetInk)}
.step.done .smeta{color:var(--green)}
.progwrap{margin:22px 0 6px;display:none}
.progwrap.show{display:block}
.progtop{display:flex;align-items:baseline;justify-content:space-between;margin-bottom:9px}
.progtop .lbl{font-size:12.5px;font-weight:600;color:var(--ink2)}
.progtop .pct{font-family:var(--mono);font-size:15px;font-weight:800;color:var(--violetInk)}
.track{height:8px;border-radius:99px;background:#E5E3EE;overflow:hidden}
.spinner{width:15px;height:15px;border-radius:50%;border:2px solid var(--violetSoft);
  border-top-color:var(--violet);animation:spin .7s linear infinite;display:inline-block;
  vertical-align:-2px;box-sizing:border-box}
.pspin{margin-right:9px}
.step.active .dot .spinner{width:13px;height:13px;border-color:#CFD6FF;border-top-color:var(--violet)}
@keyframes spin{to{transform:rotate(360deg)}}
.fill{height:100%;border-radius:99px;width:0%;
  background:linear-gradient(90deg,var(--violet),#6276E8);transition:width .5s ease;
  box-shadow:0 0 12px -2px rgba(58,87,214,.6)}
.console{margin-top:18px;background:#15151F;border:1px solid #2A2A38;border-radius:12px;overflow:hidden;display:none}
.console.show{display:block}
.console .ctop{display:flex;align-items:center;gap:7px;padding:9px 14px;background:#1D1D29;border-bottom:1px solid #2A2A38}
.console .ctop .cd{width:9px;height:9px;border-radius:50%}
.console .ctop .lbl{margin-left:6px;font-family:var(--mono);font-size:10.5px;font-weight:600;color:#7E7C8C}
.console .lines{padding:12px 16px;max-height:200px;overflow-y:auto;font-family:var(--mono);font-size:11.5px;line-height:1.85}
.console .lines::-webkit-scrollbar{width:8px}
.console .lines::-webkit-scrollbar-thumb{background:#34343F;border-radius:8px}
.cl{white-space:pre-wrap;color:#B7B5C4}
.cl.ok{color:#5BD99A}.cl.err{color:#FF8A8F}.cl.warn{color:#F2C94C}.cl.dim{color:#6B6979}
.actions{display:flex;gap:12px;margin-top:20px;padding-top:6px;align-items:center}
.btn{height:48px;border-radius:12px;border:0;cursor:pointer;font:800 14px var(--ui);
  display:inline-flex;align-items:center;justify-content:center;gap:9px;transition:background .15s,transform .05s}
.btn:active{transform:translateY(1px)}
.btn svg{width:17px;height:17px}
.btn-primary{flex:1;background:var(--violet);color:#fff;box-shadow:0 10px 22px -10px rgba(58,87,214,.9)}
.btn-primary:hover{background:var(--violetH)}
.btn-primary[disabled]{background:#BFC6E8;box-shadow:none;cursor:default}
.btn-green{background:var(--green);color:#fff;box-shadow:0 10px 22px -10px rgba(31,138,82,.85)}
.btn-green:hover{background:#188044}
.done-note{display:flex;align-items:center;gap:9px;font-size:13px;font-weight:700;color:var(--green)}
.done-note.err{color:var(--red)}
.done-note svg{width:18px;height:18px}
</style></head>
<body>
<div class="win">
  <div class="winbar pywebview-drag-region"></div>
  <div class="wctl">
    <button class="wbtn min" title="Minimize" onclick="winMin()">&#8211;</button>
    <button class="wbtn close" title="Close" onclick="winClose()">&#10005;</button>
  </div>
  <div class="accent pywebview-drag-region"></div>
  <div class="head">__LOGO__<div class="tagline">AI test cases for Azure DevOps, Jira &amp; TestRail</div></div>
  <div class="divider"></div>
  <div class="body">
    <p class="lead" id="lead">Ready to install</p>
    <p class="leadsub" id="leadsub">This installs the Python packages QA Studio needs and, if you like, adds a Desktop shortcut so you can launch it any time. Takes about a minute.</p>

    <label class="optrow" id="optshortcut">
      <input type="checkbox" id="mkshortcut" checked/>
      <span>Create a desktop shortcut</span>
    </label>

    <div class="steps" id="steps">
      <div class="step wait" data-i="0"><span class="dot">1</span><span class="stext">Check Python &amp; upgrade pip</span><span class="smeta">~5s</span></div>
      <div class="step wait" data-i="1"><span class="dot">2</span><span class="stext">Install required packages</span><span class="smeta"></span></div>
      <div class="step wait" data-i="2"><span class="dot">3</span><span class="stext">Create Desktop shortcut</span><span class="smeta"></span></div>
    </div>

    <div class="progwrap" id="progwrap">
      <div class="progtop"><span class="lbl"><span class="spinner pspin" id="pspin"></span><span id="proglbl">Installing&hellip;</span></span><span class="pct" id="pct">0%</span></div>
      <div class="track"><div class="fill" id="fill"></div></div>
    </div>

    <div class="console" id="console">
      <div class="ctop"><span class="cd" style="background:#FF5F57"></span><span class="cd" style="background:#FEBC2E"></span><span class="cd" style="background:#28C840"></span><span class="lbl">install log</span></div>
      <div class="lines" id="lines"></div>
    </div>

    <div class="actions" id="actions">
      <button class="btn btn-primary" id="install" onclick="startInstall()">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12M7 10l5 5 5-5M5 21h14"/></svg>
        Install __APP__
      </button>
    </div>
  </div>
</div>

<script>
const $=s=>document.querySelector(s);
const APP="__APP__";
function winClose(){
  try{ if(window.pywebview&&pywebview.api&&pywebview.api.close){ pywebview.api.close(); return; } }catch(e){}
  try{ window.close(); }catch(e){}
}
function winMin(){
  try{ if(window.pywebview&&pywebview.api&&pywebview.api.minimize){ pywebview.api.minimize(); } }catch(e){}
}
function setStep(i,state,meta){
  const el=document.querySelector('.step[data-i="'+i+'"]'); if(!el)return;
  el.className='step '+state;
  const dot=el.querySelector('.dot');
  if(state==='done')dot.innerHTML='&#10003;';
  else if(state==='error')dot.innerHTML='&#10005;';
  else if(state==='active')dot.innerHTML='<span class="spinner"></span>';
  else dot.textContent=String(i+1);
  if(meta!=null)el.querySelector('.smeta').textContent=meta;
}
function logLine(tone,msg){
  const box=$('#lines');const d=document.createElement('div');
  d.className='cl '+(tone||'dim');d.textContent=msg;box.appendChild(d);
  box.scrollTop=box.scrollHeight;
}
function setProgress(v){$('#fill').style.width=v+'%';$('#pct').textContent=Math.round(v)+'%';}
function startInstall(){
  var mk=$('#mkshortcut'); var wantSc=mk?mk.checked:true;
  if(mk)mk.disabled=true;
  var row=$('#optshortcut'); if(row)row.classList.add('locked');
  $('#install').disabled=true;$('#install').innerHTML='Installing&hellip;';
  $('#progwrap').classList.add('show');
  fetch('/install',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({shortcut:wantSc})});
}
function onDone(sc){
  var ps=$('#pspin'); if(ps)ps.style.display='none';
  $('#lead').textContent='Installation complete';$('#lead').style.color='var(--green)';
  var sub='QA Studio is ready.';
  if(sc==='ok')sub+=' A shortcut has been added to your Desktop.';
  else if(sc==='skipped')sub+=' No desktop shortcut was created.';
  else if(sc==='failed')sub+=" We couldn't place a desktop shortcut — use Launch below any time.";
  $('#leadsub').textContent=sub;
  $('#proglbl').textContent='All set';
  $('#actions').innerHTML=
    '<div class="done-note"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/></svg>Setup finished successfully</div>'+
    '<button class="btn btn-green" style="flex:0 0 auto;padding:0 26px" onclick="launch()">Launch '+APP+' &rarr;</button>';
}
function onFail(msg){
  var ps=$('#pspin'); if(ps)ps.style.display='none';
  $('#lead').textContent='Installation failed';$('#lead').style.color='var(--red)';
  $('#leadsub').textContent=msg||'Something went wrong.';
  $('#actions').innerHTML=
    '<div class="done-note err"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>Install failed</div>'+
    '<button class="btn btn-primary" style="flex:0 0 auto;padding:0 24px" onclick="retry()">Retry</button>';
}
function launch(){
  fetch('/launch',{method:'POST'});
  setTimeout(function(){
    try{ if(window.pywebview&&pywebview.api&&pywebview.api.close){ pywebview.api.close(); return; } }catch(e){}
    try{ window.close(); }catch(e){}
    document.body.innerHTML='<div style="font:600 15px var(--ui);color:#6B6975;text-align:center;padding-top:60px">QA Studio is launching&hellip; you can close this window.</div>';
  },500);
}
function retry(){location.reload();}
window.addEventListener('beforeunload',function(){try{navigator.sendBeacon('/shutdown');}catch(e){}});

const es=new EventSource('/events');
es.onmessage=function(e){
  if(!e.data)return;var ev;try{ev=JSON.parse(e.data);}catch(_){return;}
  if(ev.type==='log')logLine(ev.tone,ev.msg);
  else if(ev.type==='progress')setProgress(ev.value);
  else if(ev.type==='step')setStep(ev.i,ev.state,ev.meta);
  else if(ev.type==='status'){if(ev.title)$('#lead').textContent=ev.title;if(ev.desc)$('#leadsub').textContent=ev.desc;}
  else if(ev.type==='done')onDone(ev.shortcut);
  else if(ev.type==='fail')onFail(ev.msg);
};
</script>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silence console noise
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _same_origin(self):
        """Only this installer's own page may drive it. Any web page can send a
        request to 127.0.0.1: a cross-site one carries a foreign Origin, and a
        DNS-rebinding one a foreign Host, so both must name this server."""
        port = self.server.server_address[1]
        own = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "").strip().lower() not in own:
            return False
        origin = (self.headers.get("Origin") or "").strip().lower()
        return not origin or origin in {"http://" + h for h in own}

    def do_GET(self):
        if not self._same_origin():
            self._send(403, "forbidden", "text/plain")
            return
        if self.path in ("/", "/index.html"):
            self._send(200, _page())
        elif self.path == "/events":
            self._sse()
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        if not self._same_origin():
            self._send(403, "forbidden", "text/plain")
            return
        if self.path == "/install":
            if not _STATE["started"]:
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = self.rfile.read(n).decode("utf-8") if n else ""
                    _STATE["shortcut"] = bool(json.loads(body).get("shortcut", True)) if body else True
                except Exception:
                    _STATE["shortcut"] = True
                _STATE["started"] = True
                threading.Thread(target=_work, daemon=True).start()
            self._send(200, "ok", "text/plain")
        elif self.path == "/launch":
            _launch_app()
            self._send(200, "ok", "text/plain")
            # Give the detached app a moment to come up before we tear down the
            # installer window/server.
            threading.Thread(target=self._delayed_shutdown, args=(1.5,), daemon=True).start()
        elif self.path == "/shutdown":
            self._send(200, "ok", "text/plain")
            # Only shut down once the install is finished, so an accidental
            # navigation mid-install doesn't kill the process.
            if _STATE["finished"]:
                threading.Thread(target=self._delayed_shutdown, args=(0.3,), daemon=True).start()
        else:
            self._send(404, "not found", "text/plain")

    def _sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        idx = 0
        try:
            while True:
                with _COND:
                    while idx >= len(_EVENTS):
                        if not _COND.wait(timeout=15):
                            break
                    pending = _EVENTS[idx:]
                    idx = len(_EVENTS)
                if pending:
                    for ev in pending:
                        self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                else:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except Exception:
            return

    def _delayed_shutdown(self, delay):
        time.sleep(delay)
        try:
            self.server.shutdown()
        except Exception:
            pass
        os._exit(0)


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _acquire_single_instance():
    import tempfile
    lock_path = os.path.join(tempfile.gettempdir(), "qastudio_installer.lock")
    try:
        if os.name == "nt":
            try:
                fh = open(lock_path, "x")
            except FileExistsError:
                try:
                    os.remove(lock_path); fh = open(lock_path, "x")
                except Exception:
                    return None
            fh.write(str(os.getpid())); fh.flush()
            return fh
        else:
            import fcntl
            fh = open(lock_path, "w")
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
    except Exception:
        return None


def _log(msg):
    """Print and also append to a log file, so diagnostics survive when the
    installer is launched windowless (pythonw, no console)."""
    line = f"[installer] {msg}"
    try:
        print(line)
    except Exception:
        pass
    try:
        import tempfile
        with open(os.path.join(tempfile.gettempdir(), "qastudio_installer.log"),
                  "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _set_app_user_model_id():
    """Give this process its own Windows taskbar identity so the installer groups
    under QA Studio (with app.ico) instead of inheriting pythonw.exe's icon."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("QAStudio.Setup")
    except Exception:
        pass


def _ensure_pywebview():
    """Make sure pywebview (and its Windows backend) is importable. If it isn't,
    pip-install it on the fly so the native window works even when the installer
    was launched directly rather than via install.bat. Returns True if usable."""
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        pass
    _log("installing native-window backend (pywebview)…")
    pkgs = ["pywebview>=5.0"]
    if os.name == "nt":
        pkgs.append("pythonnet")   # EdgeChromium/WebView2 backend on Windows
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        # Pinned to requirements.txt: this window keeps them loaded, so the
        # package step must find the exact same versions already installed.
        pins = ["-c", REQ_FILE] if os.path.isfile(REQ_FILE) else []
        subprocess.run([sys.executable, "-m", "pip", "install",
                        "--disable-pip-version-check", *pkgs, *pins],
                       creationflags=flags, check=False)
    except Exception as ex:
        _log(f"pip install pywebview failed: {ex}")
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


def _open_app_window(url):
    """Open the installer as a true native desktop window.

    Order of preference:
      1) pywebview — a real OS-native window (no browser chrome at all). If it
         isn't installed we try to install it on the fly first.
      2) Edge/Chrome `--app` mode — chromeless window if pywebview is unavailable.
      3) Default browser tab — last-resort fallback.
    """
    W, H = 540, 600

    # 1) Native window via pywebview (best path) — self-install if needed
    if _ensure_pywebview():
        try:
            import webview

            class _WinApi:
                """Bridge so the custom ✕ / minimize buttons can drive the
                frameless window (which has no OS title bar)."""
                def set_window(self, w):
                    self._w = w
                def close(self):
                    try:
                        self._w.destroy()
                    except Exception:
                        os._exit(0)
                def minimize(self):
                    try:
                        self._w.minimize()
                    except Exception:
                        pass

            _log("opening native window (pywebview)")
            _api = _WinApi()
            # Create the window with the best look the backend supports, degrading
            # transparent → frameless → plain. NEVER fall through to a browser just
            # because transparency/frameless isn't available. (background_color must
            # be a 6-digit hex — passing an 8-digit #RRGGBBAA crashes pywebview.)
            # NOTE: we no longer request transparent=True — on machines where the
            # WebView2 backend can't actually render transparency it still creates
            # the window but paints the "transparent" area opaque, leaving an ugly
            # background slab around the card. A solid frameless card is reliable
            # everywhere; the CSS makes the card fill the window edge-to-edge.
            _win = None
            for _opts in (dict(frameless=True, easy_drag=True, on_top=True),
                          dict(on_top=True)):
                try:
                    _win = webview.create_window(
                        f"{APP_NAME} Setup", url,
                        width=W, height=H, resizable=False, min_size=(W, H),
                        js_api=_api, **_opts)
                    break
                except Exception as _e:
                    _log(f"create_window {_opts or 'plain'} failed: {_e}")
            if _win is None:
                raise RuntimeError("could not create a native window")
            _api.set_window(_win)

            # Bring the window to the foreground on open. A process launched via
            # `start` is subject to Windows' foreground-lock policy and would
            # otherwise open behind the active app. We create it on_top=True to
            # force it in front, then relax that shortly after so it isn't
            # permanently pinned above everything else.
            def _relax_on_top():
                time.sleep(1.2)
                try:
                    _win.on_top = False
                except Exception:
                    pass

            def _on_shown():
                threading.Thread(target=_relax_on_top, daemon=True).start()

            try:
                _win.events.shown += _on_shown
            except Exception:
                pass

            _start_kw = {}
            if os.path.exists(ICON_ICO):
                _start_kw["icon"] = ICON_ICO   # taskbar/window icon = app.ico
            try:
                webview.start(gui="edgechromium", **_start_kw)
            except Exception:
                try:
                    webview.start(**_start_kw)     # any backend, keep the icon
                except Exception:
                    webview.start()                # last resort: no icon kwarg
            os._exit(0)           # native window closed → stop the installer
        except Exception as ex:
            _log(f"pywebview failed ({ex}) — trying Edge/Chrome app window")
    else:
        _log("pywebview unavailable — trying Edge/Chrome app window")

    # 2) Chromium app-mode (chromeless) window
    exe = _find_chromium()
    if exe:
        try:
            import tempfile
            # A fresh private profile each run (mkdtemp is owner-only): a fixed
            # name in a shared temp folder could be pre-created by someone else.
            prof = tempfile.mkdtemp(prefix="qastudio_installer_profile_")
            flags = 0x08000000 if os.name == "nt" else 0
            _log(f"opening chromeless app window via {os.path.basename(exe)}")
            proc = subprocess.Popen(
                [exe, f"--app={url}", f"--window-size={W},{H}",
                 f"--user-data-dir={prof}", "--no-first-run",
                 "--no-default-browser-check"],
                creationflags=flags)
            return proc
        except Exception as ex:
            _log(f"app-window launch failed ({ex})")

    # 3) Fallback: default browser tab
    _log("falling back to default browser tab")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return None


def _find_chromium():
    """Locate an Edge or Chrome executable for chromeless --app mode."""
    candidates = []
    if os.name == "nt":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LocalAppData", "")
        candidates = [
            os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(local, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(local, "Google", "Chrome", "Application", "chrome.exe"),
        ]
    elif sys.platform == "darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    else:
        candidates = ["/usr/bin/google-chrome", "/usr/bin/microsoft-edge",
                      "/usr/bin/chromium", "/usr/bin/chromium-browser"]
    return next((c for c in candidates if os.path.exists(c)), None)


def main():
    _set_app_user_model_id()
    lock = _acquire_single_instance()
    if lock is None:
        return
    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    # Serve on a daemon thread so the native window (pywebview) can own the main
    # thread — pywebview requires webview.start() to run on the main thread.
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _log(f"installer running at {url}")
    _log("If a window didn't open, paste that address into your browser.")
    try:
        proc = _open_app_window(url)   # pywebview path never returns (os._exit)
    except Exception:
        proc = None
    # Chromium app-window fallback: wait for the window's process to exit, then
    # quit — so we never leave an orphaned python process behind.
    if proc is not None and hasattr(proc, "wait"):
        try:
            proc.wait()
        except Exception:
            pass
        os._exit(0)
    # Plain browser-tab fallback (no process handle): serve until the page's
    # /shutdown beacon fires or the user Ctrl-C's.
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
