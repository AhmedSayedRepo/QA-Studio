"""Hosted web mode (QA_HOSTED=1): a server process that serves one signed-in
user's browser. Files leave as downloads, nothing runs a local toolchain."""
import base64
import os
import tempfile
import unittest
from unittest import mock

import platform_caps


class _Env(unittest.TestCase):
    hosted = True

    def setUp(self):
        p = mock.patch.dict(os.environ, {"QA_HOSTED": "1" if self.hosted else ""})
        p.start()
        self.addCleanup(p.stop)
        old = platform_caps._FLET_PLATFORM
        self.addCleanup(lambda: setattr(platform_caps, "_FLET_PLATFORM", old))
        platform_caps.set_flet_platform("macos")
        self.tmp = tempfile.mkdtemp()

    def _file(self, name="a.csv", data=b"x,y\n"):
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as f:
            f.write(data)
        return path


class _Page:
    def __init__(self):
        self.services, self.tasks = [], []

    def update(self):
        pass

    def run_task(self, fn, *a):
        self.tasks.append(fn)


class HostedCaps(_Env):
    def test_desktop_browser_still_gets_downloads_and_remote_automation(self):
        self.assertTrue(platform_caps.needs_download())
        self.assertTrue(platform_caps.automation_is_remote())
        self.assertFalse(platform_caps.has_automation())
        self.assertFalse(platform_caps.has_self_update())

    def test_reveal_export_sends_the_bytes_to_the_browser(self):
        import asyncio
        import flet as ft
        sent = {}

        async def fake_save(self_, **kw):
            sent.update(kw)

        page = _Page()
        with mock.patch.object(ft.FilePicker, "save_file", fake_save):
            self.assertTrue(platform_caps.reveal_export(page, self._file()))
            asyncio.run(page.tasks[0]())
        self.assertEqual(sent, {"file_name": "a.csv", "src_bytes": b"x,y\n"})

    def test_reveal_export_reuses_one_picker_per_page(self):
        page = _Page()
        import asyncio
        import flet as ft

        async def fake_save(self_, **kw):
            pass

        with mock.patch.object(ft.FilePicker, "save_file", fake_save):
            for name in ("a.csv", "b.csv"):
                platform_caps.reveal_export(page, self._file(name))
                asyncio.run(page.tasks[-1]())
        self.assertEqual(len(page.services), 1)

    def test_missing_file_is_not_reported_as_sent(self):
        self.assertFalse(platform_caps.reveal_export(_Page(), os.path.join(self.tmp, "no")))

    def test_local_image_path_becomes_a_data_uri(self):
        src = platform_caps.image_src(self._file("logo.png", b"\x89PNG"))
        self.assertEqual(src, "data:image/png;base64," + base64.b64encode(b"\x89PNG").decode())

    def test_web_and_data_sources_are_left_alone(self):
        for src in ("https://example.com/a.png", "data:image/png;base64,AA==", "", None):
            self.assertEqual(platform_caps.image_src(src), src)


class DesktopUnchanged(_Env):
    hosted = False

    def test_flags(self):
        self.assertFalse(platform_caps.needs_download())
        self.assertFalse(platform_caps.automation_is_remote())
        self.assertFalse(platform_caps.reveal_export(_Page(), self._file()))
        path = self._file("logo.png")
        self.assertEqual(platform_caps.image_src(path), path)


class HostedPhone(_Env):
    def test_a_phone_browser_is_never_offered_the_apk(self):
        import engine
        import main
        platform_caps.set_flet_platform("android")
        app = main.QAStudio.__new__(main.QAStudio)
        with mock.patch.object(engine, "check_mobile_update") as check:
            app._check_mobile_update(force=True)
        check.assert_not_called()


class HostedPickers(_Env):
    def test_save_path_needs_no_dialog(self):
        import image_assets
        got = []
        with mock.patch.object(platform_caps, "export_base_dir", return_value=self.tmp):
            image_assets.choose_save_path(None, "t", "../../r.xlsx", ["xlsx"], got.append)
        self.assertEqual(got, [os.path.join(self.tmp, "QA Studio", "Downloads", "r.xlsx")])
        self.assertTrue(os.path.isdir(os.path.dirname(got[0])))

    def test_choose_file_stores_the_uploaded_bytes(self):
        import asyncio
        import image_assets

        class Picked:
            name, path, bytes = "..\\..\\cases.csv", None, b"a,b\n"

        class Picker:
            async def pick_files(self, **kw):
                assert kw["with_data"] is True
                return [Picked()]

        page, got = _Page(), []
        app = type("App", (), {"page": page, "_qa_file_picker": Picker()})()
        with mock.patch.object(platform_caps, "app_data_dir", return_value=self.tmp):
            image_assets.choose_file(app, "t", ["csv"], got.append)
            asyncio.run(page.tasks[0]())
        self.assertEqual(got, [os.path.join(self.tmp, "uploads", "cases.csv")])
        with open(got[0], "rb") as f:
            self.assertEqual(f.read(), b"a,b\n")


if __name__ == "__main__":
    unittest.main()
