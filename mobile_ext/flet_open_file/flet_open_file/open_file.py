"""Python side of the flet_open_file extension — a Flet Service that opens a
local file with the OS default handler.

Used by the in-app updater: opening a .apk this way makes Android hand it
straight to the package installer, skipping the share-sheet app chooser that
ft.Share produced. Modeled on flet_local_auth / flet_secure_storage (same Flet
0.85 @control + Service + _invoke_method pattern).

open() only opens the installer, where the person confirms. install() (see
mobile_update.py) uses PackageInstaller instead: on Android 12+ an app updating
itself is not asked. The one-time "Allow from this source" grant still applies.
"""
from flet.controls.base_control import control
from flet.controls.services.service import Service


@control("OpenFile")
class OpenFile(Service):
    """Opens a local file path with the platform's default handler."""

    async def open(self, path: str) -> str:
        """Open `path`. Returns the plugin's result type as a string
        ("done", "noAppToOpen", "permissionDenied", "fileNotFound", "error").
        Never raises — failures come back as a string so the caller can fall
        back to the share sheet."""
        return str(await self._invoke_method("open", {"path": path}) or "")

    async def uninstall(self, package: str) -> str:
        """Show Android's "Uninstall this app?" prompt for `package` (needs
        REQUEST_DELETE_PACKAGES). Returns "done" when the prompt was opened,
        "settings" when only the app's system settings page could be opened
        (the user taps Uninstall there), or "error". Never raises."""
        return str(await self._invoke_method(
            "uninstall", {"package": package}) or "")

    async def update_state(self):
        """{"allowed": bool} when this build can install updates itself
        ("allowed" is Android's "install unknown apps" switch), else None."""
        return await self._invoke_method("update_state", timeout=30)

    async def update_settings(self) -> str:
        """Open the "install unknown apps" screen for this app."""
        return str(await self._invoke_method("update_settings", timeout=30) or "")

    async def ask_notify(self) -> str:
        """Ask for the notification permission (Android 13+), once Android
        still shows the question. Returns when it was answered."""
        return str(await self._invoke_method("ask_notify", timeout=120) or "")

    async def install(self, path: str, interactive: bool, title: str, text: str) -> str:
        """Replace this app with the APK at `path`. `interactive`: the person
        pressed, so Android may ask them, and a notification with `title` and
        `text` offers to open the app again. Returns "done", "asked" (Android is
        asking), "needs_user" (it would have to ask and nobody is looking),
        "not_newer" or "failed"."""
        return str(await self._invoke_method(
            "install", {"path": path, "interactive": interactive,
                        "title": title, "text": text}, timeout=180) or "")
