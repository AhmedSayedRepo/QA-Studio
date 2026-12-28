"""platform_caps.py — single source of truth for platform-dependent capabilities.

Mobile Phase 0 (see MOBILE_PLAN.md): every Windows-/desktop-only feature is
asked about HERE instead of call sites sprinkling `os.name == "nt"` checks or
calling Windows-only APIs (os.startfile, DPAPI, ctypes clipboard) directly.
On today's Windows desktop every capability answers True, so behavior is
unchanged; a future `flet build apk/ipa` gets correct answers for free.

Static (process-level) facts are computed from `os.name`/`sys.platform`.
Whether we're on a MOBILE Flet client is only knowable at runtime from the
page, so main() records it once via set_flet_platform(page.platform).
"""
import base64
import functools
import os
import strings

_FLET_PLATFORM = ""   # "windows" | "macos" | "linux" | "android" | "ios"


def set_flet_platform(p):
    """Record the Flet page platform once at startup (main.py's main()).

    `page.platform` is a PagePlatform ENUM, not a string — str() gives
    'PagePlatform.ANDROID', so the old str().lower() produced
    'pageplatform.android' and never matched 'android' (confirmed live: the
    desktop rail rendered on a phone because is_mobile() stayed False).
    Normalize to a bare token: prefer the enum's .value, else the part after
    the last '.', lowercased."""
    global _FLET_PLATFORM
    s = getattr(p, "value", None) or str(p or "")
    _FLET_PLATFORM = s.split(".")[-1].strip().lower()


def is_windows():
    return os.name == "nt"


def is_mobile():
    return _FLET_PLATFORM in ("android", "ios")


def is_hosted():
    """True when this process serves one signed-in user's browser from a server
    (deploy/web). The user can't reach the server's disk or desktop, so files
    go out as browser downloads and nothing runs a local toolchain."""
    return os.environ.get("QA_HOSTED", "").strip().lower() in ("1", "true", "yes")


def needs_download():
    """A finished file must be handed to the user (phone or hosted web)."""
    return is_mobile() or is_hosted()


def has_automation():
    """The Automation screen generates Selenium/Playwright/Cypress projects
    into local folders and pushes them with git — needs a real desktop
    filesystem and toolchain, meaningless on a phone or a hosted server."""
    return not (is_mobile() or is_hosted())


def has_automation_screen():
    """The Automation screen is shown everywhere: on a phone it queues the run
    for the GitHub Actions worker instead of generating locally."""
    return True


def automation_is_remote():
    """Phone: Automation runs remotely (headless Chrome on the runner, project
    pushed to Git) — there is no local folder or toolchain."""
    return is_mobile() or is_hosted()


def has_self_update():
    """Zipball-over-install self-update: Windows desktop only. Forbidden by
    App Store policy on iOS and replaced by store distribution on mobile."""
    return is_windows() and not (is_mobile() or is_hosted())


def app_data_dir():
    """The one canonical PERSISTENT, writable app-data dir (`.qa_tool` on
    desktop).

    THE BUG CLASS THIS ENDS: `os.path.expanduser("~")` does NOT resolve to a
    writable, relaunch-surviving location on an Android Flet build — it lands
    on /data. Every module that built its own `~/.qa_tool` path therefore
    silently failed to write on mobile. That has now bitten five separate
    times: mobile_prefs (onboarding + biometric flags never persisted), the
    exporters ("[Errno 13] Permission denied: '/data/QA Studio'"), the
    Supabase session cache (sign-in never persisted, so biometric unlock had
    nothing to restore — four rounds of misdiagnosis), the diagnostics log
    (which is WHY those were undiagnosable), and the caches below.

    Deliberately reads FLET_APP_STORAGE_DATA directly rather than going
    through is_mobile(): callers like store.py are imported long before
    set_flet_platform() runs, so is_mobile() would still be False there.

    Use this for anything the app must READ BACK LATER. For user-facing
    exports use export_base_dir() instead (same resolution, but semantically
    the place files are written for the user to share out)."""
    d = os.environ.get("FLET_APP_STORAGE_DATA")
    if d:
        try:
            os.makedirs(d, exist_ok=True)
            return d
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), ".qa_tool")


def export_base_dir():
    """Base directory for generated export files (Regression/Sprint/Task
    Manager/AI Usage reports all build `<base>/QA Studio/<kind>/…`).

    On desktop this is the user's home (~/QA Studio/…), unchanged. On mobile
    `os.path.expanduser("~")` resolves to a NON-writable location (e.g. /data),
    so every export died with `[Errno 13] Permission denied: '/data/QA Studio'`.
    Use Flet's guaranteed-writable app-private data dir (FLET_APP_STORAGE_DATA)
    there instead — the same durable location mobile_prefs uses. The file is
    then delivered off-device via reveal_export()'s OS share sheet, since the
    user has no direct filesystem access to that sandbox."""
    if is_mobile():
        base = os.environ.get("FLET_APP_STORAGE_DATA")
        if base:
            return base
    return os.path.expanduser("~")


def open_folder(path):
    """Open a folder in the OS file explorer where supported (Windows
    Explorer via os.startfile). Safe no-op elsewhere — returns True only if
    an open was actually attempted, so callers can adjust their toast."""
    try:
        if is_windows():
            os.startfile(path)  # noqa: S606 — Windows-only, guarded above
            return True
    except Exception:
        pass
    return False


def image_src(path):
    """`path` as something ft.Image can show. A hosted browser can't read the
    server's disk, so a local file is inlined as a data URI there."""
    if not is_hosted() or not path or not os.path.isfile(path):
        return path
    return _data_uri(path, os.path.getmtime(path))


@functools.lru_cache(maxsize=32)   # the login backdrop is re-used every render
def _data_uri(path, _mtime):
    ext = os.path.splitext(path)[1].lstrip(".").lower() or "png"
    mime = "image/jpeg" if ext in ("jpg", "jpeg") else "image/" + ext
    with open(path, "rb") as f:
        return "data:%s;base64,%s" % (mime, base64.b64encode(f.read()).decode("ascii"))


def _browser_download(page, path):
    """Send a file the server wrote to the user's browser as a download."""
    try:
        import flet as ft
        with open(path, "rb") as f:
            data = f.read()
    except Exception:
        return False
    if not data:
        return False

    async def _do():
        try:
            # Attached here, on the page's own loop: a picker created on a
            # worker thread is never mounted, and then it can't be called.
            picker = getattr(page, "_qa_download_picker", None)
            if picker is None:
                picker = page._qa_download_picker = ft.FilePicker()
                page.services.append(picker)
                page.update()
            await picker.save_file(file_name=os.path.basename(path), src_bytes=data)
        except Exception as ex:
            try:
                import diag_log
                diag_log.log("platform_caps.download", ex)
            except Exception:
                pass

    try:
        page.run_task(_do)
        return True
    except Exception:
        return False


def reveal_export(page, path):
    """MOBILE_PLAN.md Phase 0: every export writer (Regression/Sprint Plan/
    AI Usage/Task Manager) hands back a path under a local app-data folder.
    On desktop that's real and open_folder() pops Explorer at it. On mobile
    that path is inside the app's sandboxed storage — there is no Explorer,
    the user has no filesystem access to it at all, and a toast that just
    prints the path is meaningless. The only way the file actually leaves
    the device is the OS share sheet (ft.Share/ft.ShareFile — confirmed part
    of core flet==0.85.3, no new native dependency, same posture as
    mobile_wakelock.py).

    Fire-and-forget via page.run_task(), same async-bridging shape used
    throughout this codebase's mobile modules (see secure_store_mobile.py's
    docstring for why: share_files() is `async def`, and blocking the
    event-loop thread from a sync on_click handler would deadlock).
    Desktop path is untouched — this only ever does something when
    is_mobile() or is_hosted() is True.
    """
    if page is not None and is_hosted():
        return _browser_download(page, path)
    if not is_mobile() or page is None:
        return False
    try:
        import flet as ft
        if not hasattr(ft, "Share"):
            return False
    except Exception:
        return False

    # The share sheet hides the app: no self-update underneath it.
    import mobile_update
    mobile_update.left_for_another_app()

    async def _do():
        try:
            svc = ft.Share()
            page.services.append(svc)
            page.update()
            await svc.share_files(
                [ft.ShareFile.from_path(path, name=os.path.basename(path))],
                title=strings.t("pcap_save_or_send"))
        except Exception:
            pass

    try:
        page.run_task(_do)
        return True
    except Exception:
        return False
