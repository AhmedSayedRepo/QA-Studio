"""Android self-update (mobile_update.py + flet_open_file's installer)."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import mobile_update as M  # noqa: E402


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class _Resp:
    def __init__(self, body, length=None):
        self.body = body
        self.headers = {"content-length": str(len(body) if length is None else length)}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield self.body


class Download(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "qa-studio.apk")

    def test_keeps_a_complete_file_and_does_not_fetch_it_again(self):
        seen = []
        with mock.patch.object(M.requests, "get", return_value=_Resp(b"apk")) as get:
            M.download("u", self.path, "4.3.0", lambda d, t: seen.append((d, t)))
            M.download("u", self.path, "4.3.0")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(seen, [(3, 3)])
        self.assertEqual(M.cached_version(self.path), "4.3.0")

    def test_a_newer_version_replaces_the_old_file(self):
        with mock.patch.object(M.requests, "get", side_effect=[_Resp(b"old"), _Resp(b"new!")]):
            M.download("u", self.path, "4.3.0")
            M.download("u", self.path, "4.3.1")
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), b"new!")

    def test_a_cut_off_download_leaves_nothing_to_install(self):
        with mock.patch.object(M.requests, "get", return_value=_Resp(b"ap", length=10)):
            with self.assertRaises(IOError):
                M.download("u", self.path, "4.3.0")
        self.assertIsNone(M.cached_version(self.path))
        self.assertFalse(os.path.exists(self.path + ".part"))


class Unseen(unittest.TestCase):
    """Installing by itself when the person leaves the app."""

    def setUp(self):
        M._left_at = None
        self.addCleanup(setattr, M, "_left_at", None)
        self.app = types.SimpleNamespace(active="run", connected=True, _dialog_depth=0)
        self.up = M.Update("u", "4.3.0", path="x")
        self.up.step, self.up.hidden = "ready", True

    def may(self, signed_in=True, **kw):
        return self.up.may_install_unseen(self.app, signed_in, **kw)

    def test_at_rest(self):
        self.assertTrue(self.may())

    def test_not_while_work_is_running(self):
        for flag in M.BUSY_FLAGS:
            setattr(self.app, flag, True)
            self.assertFalse(self.may(), flag)
            setattr(self.app, flag, False)

    def test_not_under_an_open_dialog_except_the_update_notice(self):
        self.app._dialog_depth = 1
        self.assertFalse(self.may())
        self.assertTrue(self.may(own_dialogs=1))
        self.app._dialog_depth = 2
        self.assertFalse(self.may(own_dialogs=1))

    def test_not_while_something_is_being_typed_in(self):
        self.assertFalse(self.may(signed_in=False))
        self.app.active = "settings"
        self.assertFalse(self.may())
        self.app.active, self.app.connected = "setup", False
        self.assertFalse(self.may())
        self.app.connected = True
        self.assertTrue(self.may())

    def test_not_after_the_app_sent_the_person_elsewhere(self):
        M.left_for_another_app()
        self.assertFalse(self.may())

    def test_not_when_on_screen_waiting_pressed_or_known_to_ask(self):
        for attr, value in (("hidden", False), ("step", "downloading"),
                            ("wanted", True), ("asks", True)):
            old = getattr(self.up, attr)
            setattr(self.up, attr, value)
            self.assertFalse(self.may(), attr)
            setattr(self.up, attr, old)


class Wiring(unittest.TestCase):
    BASE = ("mobile_ext", "flet_open_file", "flutter", "flet_open_file")

    def test_the_installer_is_built_into_the_extension(self):
        self.assertIn("pluginClass: SelfUpdatePlugin", _read(*self.BASE, "pubspec.yaml"))
        manifest = _read(*self.BASE, "android", "src", "main", "AndroidManifest.xml")
        for name in ("REQUEST_INSTALL_PACKAGES", "UPDATE_PACKAGES_WITHOUT_USER_ACTION",
                     "POST_NOTIFICATIONS", "MY_PACKAGE_REPLACED"):
            self.assertIn(name, manifest)
        java = _read(*self.BASE, "android", "src", "main", "java", "com", "qastudio",
                     "selfupdate", "SelfUpdatePlugin.java")
        self.assertIn("USER_ACTION_NOT_REQUIRED", java)

    def test_python_dart_and_java_use_the_same_names(self):
        py = _read("mobile_ext", "flet_open_file", "flet_open_file", "open_file.py")
        dart = _read(*self.BASE, "lib", "src", "open_file.dart")
        for name in ("update_state", "update_settings", "ask_notify", "install"):
            self.assertIn('"%s"' % name, py)
            self.assertIn('"%s"' % name, dart)

    def test_every_text_is_in_all_seven_languages(self):
        import strings
        keys = strings._SELF_UPDATE_I18N["en"].keys()
        self.assertEqual(len(strings._SELF_UPDATE_I18N), 7)
        for lang, values in strings._SELF_UPDATE_I18N.items():
            self.assertEqual(values.keys(), keys, lang)


if __name__ == "__main__":
    unittest.main()
