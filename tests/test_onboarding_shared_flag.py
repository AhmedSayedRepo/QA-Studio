"""Walkthrough reopened on every desktop launch: finishing it while signed in
only saved "onboarded" in the per-user file, but launch reads the shared file."""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import store  # noqa: E402

try:
    import main  # noqa: E402
except Exception:          # flet not installed (CI sandbox)
    main = None


@unittest.skipIf(main is None, "main.py needs flet")
class SharedOnboardedFlag(unittest.TestCase):
    def test_finish_while_signed_in_marks_shared_file(self):
        tmp = tempfile.mkdtemp()
        shared = os.path.join(tmp, "creds.dat")
        user = os.path.join(tmp, "creds_u1.dat")
        with mock.patch.object(store, "CRED_DIR", tmp), \
                mock.patch.object(store, "_DEFAULT_FILE", shared), \
                mock.patch.object(store, "CRED_FILE", user), \
                mock.patch.object(store, "_KEY_FILE", os.path.join(tmp, ".k")), \
                mock.patch.object(store, "_mobile", None):
            main.QAStudio._mark_shared_onboarded()
            self.assertEqual(store.CRED_FILE, user)      # selection restored
            store.CRED_FILE = shared
            self.assertTrue(store.load().get("onboarded"))
            store.CRED_FILE = user


if __name__ == "__main__":
    unittest.main()
