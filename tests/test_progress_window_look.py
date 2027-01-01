"""The generated projects' progress window looks like QA Studio and follows its
light / dark mode, which the app keeps in a small file."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import automation_targets as A
import engine as E
import platform_caps as PC

NODE = shutil.which("node")


class ProgressWindowLook(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.mode_file = os.path.join(self.home, *PC.UI_MODE_FILE.split("/"))

    def test_the_app_writes_the_mode_the_windows_read(self):
        import main
        with mock.patch("os.path.expanduser", return_value=self.home), \
                mock.patch.object(main.platform_caps, "is_mobile", return_value=False):
            main.QAStudio._persist_theme(None, "dark")
            main.QAStudio._persist_theme(None, "something else")
        with open(self.mode_file, encoding="utf-8") as f:
            self.assertEqual(f.read(), "dark")
        for text in (E._progress_window("p"), A.progress_window_java(), A._PROGRESS_JS):
            self.assertIn(PC.UI_MODE_FILE, text)
            self.assertNotIn("__MODE_FILE__", text)

    @unittest.skipUnless(NODE, "node not installed")
    def test_the_browser_page_follows_the_mode(self):
        with open(os.path.join(self.home, "progress.js"), "w", encoding="utf-8") as f:
            f.write(A._PROGRESS_JS)
        with open(os.path.join(self.home, "t.js"), "w", encoding="utf-8") as f:
            f.write("""require('child_process').spawn = () => ({ on() {}, unref() {}, pid: 0 });
const p = require('./progress'), http = require('http');
p.start(1).then((port) => http.get({ host: '127.0.0.1', port, path: '/' }, (r) => {
  let b = ''; r.on('data', (c) => b += c);
  r.on('end', () => { console.log('dark=' + b.includes('<html data-mode="dark">')); process.exit(0); }); }));
""")
        env = dict(os.environ, HOME=self.home, USERPROFILE=self.home, PROGRESS="on")
        env.pop("CI", None)
        run = lambda: subprocess.run([NODE, "t.js"], cwd=self.home, env=env, capture_output=True, text=True, timeout=60).stdout
        self.assertIn("dark=false", run())            # no file: the app's default, light
        os.makedirs(os.path.dirname(self.mode_file))
        with open(self.mode_file, "w", encoding="utf-8") as f:
            f.write("dark")
        self.assertIn("dark=true", run())


if __name__ == "__main__":
    unittest.main()
