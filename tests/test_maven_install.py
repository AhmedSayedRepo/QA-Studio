"""Selenium projects get their Maven the way Playwright and Cypress get their npm
packages: QA Studio downloads a private copy when the PC has none."""
import hashlib
import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import engine as E  # noqa: E402
import platform_caps  # noqa: E402

TOP = "apache-maven-%s/" % E.MAVEN_VERSION


def _zip(extra=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in ("bin/mvn", "bin/mvn.cmd", "lib/maven-core.jar"):
            z.writestr(TOP + name, "x")
        for name in extra:
            z.writestr(name, "evil")
    return buf.getvalue()


class _Reply:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, size):
        for i in range(0, len(self.data), 16):
            yield self.data[i:i + 16]


class MavenInstall(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.on_path = {"java": "/usr/bin/java"}
        self.said, self.asked = [], []
        real = shutil.which
        for p in (mock.patch.object(platform_caps, "app_data_dir", lambda: self.dir),
                  mock.patch.object(shutil, "which",
                                    lambda c, *a, **k: self.on_path.get(c) if c in ("mvn", "java") else real(c, *a, **k)),
                  mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("JAVA_HOME", None)

    def cb(self, m, *a):
        self.said.append(m)

    def ensure(self, data, sha=None, status=200, stop=lambda: False):
        def get(url, **kw):
            self.asked.append(url)
            if isinstance(data, Exception):
                raise data
            return _Reply(data, status)
        body = data if isinstance(data, bytes) else b""
        with mock.patch.object(E.requests, "get", get), \
                mock.patch.object(E, "MAVEN_SHA512", sha or hashlib.sha512(body).hexdigest()):
            return E.ensure_maven(self.cb, stop)

    def left_over(self):
        return [n for _, dirs, files in os.walk(self.dir) for n in dirs + files]

    def test_an_installed_maven_is_used_as_it_is(self):
        self.on_path["mvn"] = "/opt/maven/bin/mvn"
        self.assertEqual(self.ensure(_zip()), "/opt/maven/bin/mvn")
        self.assertEqual((self.asked, self.left_over()), ([], []))

    def test_a_missing_maven_is_downloaded_once(self):
        mvn = self.ensure(_zip())
        self.assertTrue(os.path.isfile(mvn))
        self.assertTrue(mvn.startswith(self.dir))
        self.assertTrue(os.name == "nt" or os.access(mvn, os.X_OK))
        self.assertTrue(all(u.startswith("https://") for u in self.asked))
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.ensure(_zip()), mvn)
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(E.find_maven(), mvn)

    def test_a_changed_download_is_refused(self):
        self.assertIsNone(self.ensure(_zip(), sha="0" * 128))
        self.assertIsNone(E.find_maven())
        self.assertEqual([n for n in self.left_over() if "mvn" in n or n.endswith(".zip")], [])

    def test_a_file_outside_its_own_folder_is_refused(self):
        for name in ("../evil.txt", TOP + "../../evil.txt", "/evil.txt", "other/evil.txt", TOP + "..\\..\\evil.txt"):
            self.assertIsNone(self.ensure(_zip([name])), name)
            self.assertIsNone(E.find_maven(), name)
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.dir), "evil.txt")))

    def test_no_connection_says_what_to_do(self):
        self.assertIsNone(self.ensure(OSError("offline")))
        self.assertEqual(len(self.asked), 2)            # the second official address was tried too
        self.assertTrue(any("Maven" in m and "connection" in m for m in self.said), self.said)

    def test_stop_ends_the_download(self):
        self.assertIsNone(self.ensure(_zip(), stop=lambda: True))
        self.assertIsNone(E.find_maven())
        self.assertLessEqual(len(self.asked), 1)

    def test_no_java_means_no_download(self):
        del self.on_path["java"]
        self.assertIsNone(self.ensure(_zip()))
        self.assertEqual(self.asked, [])
        self.assertTrue(any("Java" in m for m in self.said), self.said)

    def test_java_home_counts_as_java(self):
        del self.on_path["java"]
        home = os.path.join(self.dir, "jdk")
        os.makedirs(os.path.join(home, "bin"))
        open(os.path.join(home, "bin", "java.exe" if os.name == "nt" else "java"), "w").close()
        os.environ["JAVA_HOME"] = home
        self.assertTrue(self.ensure(_zip()))

    def test_the_official_release_is_pinned(self):
        self.assertRegex(E.MAVEN_SHA512, r"^[0-9a-f]{128}$")
        for url in E.MAVEN_URLS:
            self.assertRegex(url, r"^https://(repo\.maven\.apache\.org|archive\.apache\.org)/")

    # ---- the two places that use it ----
    def _project(self, script):
        out = os.path.join(self.dir, "project")
        os.makedirs(out, exist_ok=True)
        with mock.patch.object(E, "ensure_maven", lambda *a: self.asked.append("ensure") or sys.executable):
            return script(out)

    def test_running_the_tests_gets_maven_first(self):
        with mock.patch.object(E, "find_maven", side_effect=[None, sys.executable]):
            r = self._project(lambda out: E.run_project_tests(out, "selenium", self.cb))
        self.assertEqual(self.asked, ["ensure"])
        self.assertTrue(r["ran"])

    def test_generating_gets_maven_first(self):
        self._project(lambda out: E.maven_prefetch(out, self.cb))
        self.assertEqual(self.asked, ["ensure"])
        self.assertTrue(any("compiling (mvn test-compile)" in m for m in self.said), self.said)

    def test_the_run_is_skipped_when_maven_cannot_be_had(self):
        with mock.patch.object(E, "ensure_maven", lambda *a: None):
            r = E.run_project_tests(self.dir, "selenium", self.cb)
        self.assertFalse(r["ran"])


if __name__ == "__main__":
    unittest.main()
