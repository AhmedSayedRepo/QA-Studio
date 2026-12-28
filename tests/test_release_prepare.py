"""tools/release_prepare.py: the version the GitHub release workflows pick."""
import unittest

from tools import release_prepare as rp


class NextVersionTests(unittest.TestCase):
    def test_goes_up_by_one_patch(self):
        self.assertEqual(rp.next_version("4.2.1", "4.2.1", False), "4.2.2")

    def test_reuses_a_version_the_channel_has_not_had(self):
        # Android is at 4.2.0, desktop already released 4.2.1 from this code.
        self.assertEqual(rp.next_version("4.2.1", "4.2.0", False), "4.2.1")

    def test_changed_code_never_reuses_a_version(self):
        self.assertEqual(rp.next_version("4.2.1", "4.2.0", True), "4.2.2")

    def test_typed_version_must_be_newer(self):
        self.assertEqual(rp.next_version("4.2.1", "4.2.1", True, "4.3.0"), "4.3.0")
        with self.assertRaises(ValueError):
            rp.next_version("4.2.1", "4.2.1", True, "4.2.1")
        with self.assertRaises(ValueError):
            rp.next_version("4.2.1", "4.2.1", True, "next")

    def test_commit_notes_drop_housekeeping(self):
        self.assertEqual(
            rp.commit_notes(["Release v4.2.1", "ci: x", "Add motion", "docs(readme): y", "Add motion"]),
            ["Add motion"])


if __name__ == "__main__":
    unittest.main()
