"""Reports, files and folders open in FRONT of QA Studio: through its window,
never through os.startfile from this (background) process."""
import asyncio
import os
import pathlib
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import mobile_url_launcher as M  # noqa: E402
import platform_caps as P  # noqa: E402


class OpenInFront(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="qa studio تقرير ")
        self.links, self.started = [], []

    def open(self, path, launch=None, known=True, call=P.open_file):
        async def ok(url):
            self.links.append(url)
        page = types.SimpleNamespace(run_task=lambda fn, *a: asyncio.run(fn(*a)))
        with mock.patch.multiple(M, _launcher=types.SimpleNamespace(launch_url=launch or ok), _page=page), \
                mock.patch.object(P, "is_windows", lambda: True), \
                mock.patch.object(P, "opens_with_an_app", lambda ext: known), \
                mock.patch.object(P.os, "startfile", self.started.append, create=True):
            return call(path)

    def file(self, name):
        path = os.path.join(self.dir, name)
        pathlib.Path(path).write_text("x")
        return path

    def test_a_report_and_a_folder_go_through_the_window(self):
        report = self.file("report 1.html")
        self.assertTrue(self.open(report))
        self.assertTrue(self.open(self.dir, call=P.open_folder))
        self.assertEqual(self.links, [pathlib.Path(p).as_uri() for p in (report, self.dir)])
        self.assertTrue(self.links[0].isascii())
        self.assertEqual(self.started, [])

    def test_windows_opens_it_when_the_window_cannot(self):
        async def boom(url):
            raise RuntimeError("no client")
        report = self.file("report.html")
        self.assertTrue(self.open(report, launch=boom))
        self.assertEqual(self.started, [report])

    def test_no_app_for_the_type_or_a_name_a_link_misreads(self):
        csv, odd = self.file("cases.csv"), self.file("run #2.html")
        self.open(csv, known=False)
        self.open(odd)
        self.assertEqual((self.links, self.started), ([], [csv, odd]))

    def test_missing_file_is_reported(self):
        for path in ("", None, os.path.join(self.dir, "gone.html")):
            self.assertFalse(self.open(path))
        self.assertEqual((self.links, self.started), ([], []))

    def test_no_screen_opens_things_its_own_way(self):
        # perf_ui.py is a separate test tool, installer.py runs without the app.
        allowed = {"platform_caps.py", "main.py", "perf_ui.py", "installer.py", "mobile_url_launcher.py"}
        own_way = re.compile(r"startfile\(|webbrowser\.open\(|xdg-open")
        found = [f.name for f in pathlib.Path(ROOT).glob("*.py") if f.name not in allowed
                 and any(own_way.search(line.split("#")[0]) for line in f.read_text(encoding="utf-8").splitlines()
                         if "spawn(" not in line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
