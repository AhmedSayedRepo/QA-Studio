"""Desktop credentials vanished in v4.1.7/v4.1.8: store.save() wrote the
encrypted file through os.open() without O_BINARY, so Windows text mode turned
every "\\n" byte into "\\r\\n" and the file never decrypted again."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import store  # noqa: E402

CREDS = {"saved_logins": [{"email": "a@b.c", "password": "pw\nwith newline"}],
         "keys": {"anthropic": "k" * 40}, "pat": "p" * 52}


class StoreBinaryWrite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            mock.patch.object(store, "CRED_DIR", self.tmp),
            mock.patch.object(store, "CRED_FILE", os.path.join(self.tmp, "creds.dat")),
            mock.patch.object(store, "_KEY_FILE", os.path.join(self.tmp, ".store_key")),
            mock.patch.object(store, "_dpapi_ok", return_value=False),
            mock.patch.object(store, "_mobile", None),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_save_opens_files_in_binary_mode(self):
        real_open = os.open
        flags_used = []

        def capture(path, flags, *a):
            flags_used.append(flags)
            return real_open(path, flags & ~0x8000, *a)

        with mock.patch.object(store, "_O_BINARY", 0x8000), \
                mock.patch.object(store.os, "open", side_effect=capture):
            self.assertTrue(store.save(dict(CREDS)))
        self.assertTrue(flags_used)
        for f in flags_used:
            self.assertTrue(f & 0x8000, "os.open without O_BINARY")

    def test_round_trip(self):
        self.assertTrue(store.save(dict(CREDS)))
        got = store.load()
        self.assertEqual(got["saved_logins"], CREDS["saved_logins"])
        self.assertEqual(got["pat"], CREDS["pat"])

    def test_file_damaged_by_text_mode_is_recovered(self):
        self.assertTrue(store.save(dict(CREDS)))
        with open(store.CRED_FILE, "rb") as f:
            good = f.read()
        self.assertIn(b"\n", good)
        with open(store.CRED_FILE, "wb") as f:
            f.write(good.replace(b"\n", b"\r\n"))   # what Windows text mode did
        got = store.load()
        self.assertEqual(got["saved_logins"], CREDS["saved_logins"])
        self.assertEqual(got["keys"], CREDS["keys"])

    def test_good_file_with_crlf_inside_ciphertext_untouched(self):
        raw = store._FERNET_MAGIC + b"abc\r\ndef"
        self.assertEqual(store._undo_text_mode(raw), raw)


if __name__ == "__main__":
    unittest.main()
