"""The Performance screen gets its JMeter the way Selenium projects get their Maven:
QA Studio downloads a private, checksum-checked copy when the PC has none."""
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
from perf.targets.jmeter import JMeterTarget  # noqa: E402

TOP = "apache-jmeter-%s/" % E.JMETER_VERSION


def _zip(extra=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in ("bin/jmeter", "bin/jmeter.bat", "bin/ApacheJMeter.jar"):
            z.writestr(TOP + name, "x")
        for name in extra:
            z.writestr(name, "evil")
    return buf.getvalue()


class _Reply:
    def __init__(self, data):
        self.data, self.status_code, self.headers = data, 200, {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, size):
        for i in range(0, len(self.data), 16):
            yield self.data[i:i + 16]


class JMeterInstall(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.on_path = {"java": "/usr/bin/java"}
        self.said, self.asked = [], []
        for p in (mock.patch.object(platform_caps, "app_data_dir", lambda: self.dir),
                  mock.patch.object(shutil, "which", lambda c, *a, **k: self.on_path.get(c)),
                  mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("JAVA_HOME", None)

    def ensure(self, data, sha=None, stop=lambda: False):
        def get(url, **kw):
            self.asked.append(url)
            if isinstance(data, Exception):
                raise data
            return _Reply(data)
        body = data if isinstance(data, bytes) else b""
        with mock.patch.object(E.requests, "get", get), \
                mock.patch.object(E, "JMETER_SHA512", sha or hashlib.sha512(body).hexdigest()):
            return E.ensure_jmeter(lambda m, *a: self.said.append(m), stop)

    def test_an_installed_jmeter_is_used_as_it_is(self):
        self.on_path["jmeter"] = "/opt/jmeter/bin/jmeter"
        self.assertEqual(self.ensure(_zip()), "/opt/jmeter/bin/jmeter")
        self.assertEqual((self.asked, os.listdir(self.dir)), ([], []))

    def test_a_missing_jmeter_is_downloaded_once(self):
        jm = self.ensure(_zip())
        self.assertTrue(jm.startswith(self.dir) and os.path.isfile(jm))
        self.assertEqual(self.ensure(_zip()), jm)
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(os.listdir(os.path.join(self.dir, "jmeter")), [TOP.strip("/")])   # nothing left over
        self.assertTrue(any("50%" in m for m in self.said), self.said)

    def test_changed_unsafe_offline_and_stopped_downloads_leave_nothing(self):
        for data, kw in ((_zip(), {"sha": "0" * 128}), (_zip(["../evil.txt"]), {}),
                         (OSError("offline"), {}), (_zip(), {"stop": lambda: True})):
            self.assertIsNone(self.ensure(data, **kw))
            self.assertEqual(os.listdir(os.path.join(self.dir, "jmeter")), [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "evil.txt")))

    def test_no_java_says_what_to_install(self):
        del self.on_path["java"]
        self.assertIsNone(self.ensure(_zip()))
        self.assertEqual(self.asked, [])
        self.assertIn("adoptium.net", self.said[-1])

    def test_the_official_release_is_pinned(self):
        self.assertRegex(E.JMETER_SHA512, r"^[0-9a-f]{128}$")
        for url in E.JMETER_URLS:
            self.assertRegex(url, r"^https://(dlcdn|archive)\.apache\.org/")

    def test_the_target_runs_the_copy_it_is_given(self):
        os.environ["JMETER_HOME"], os.environ["JAVA_HOME"] = "/gone", "/jdk"
        target = JMeterTarget()
        self.assertFalse(target.preflight()[0])
        target.jmeter_path = os.path.join(self.dir, "jm", "bin", "jmeter")
        self.assertTrue(target.preflight()[0])
        self.assertEqual(target._env()["JMETER_HOME"], os.path.join(self.dir, "jm"))
        del self.on_path["java"]
        self.assertTrue(target._env()["PATH"].startswith(os.path.join("/jdk", "bin")))


if __name__ == "__main__":
    unittest.main()
