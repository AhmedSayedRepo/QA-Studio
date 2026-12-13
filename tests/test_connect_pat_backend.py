"""Connect on Jira + Zephyr said "Azure DevOps PAT is required." when the
saved settings had no PAT: _connect demanded the Azure PAT on every backend."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ConnectPatOnlyForAzure(unittest.TestCase):
    def test_pat_check_is_gated_on_azure(self):
        with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as f:
            src = f.read()
        body = src[src.index("    def _connect(self, e=None):"):]
        body = body[:body.index("\n    def ", 10)]
        self.assertIsNone(re.search(r"if not pat:\s*\n\s*self\._err\(strings\.t\(\"main_pat_required\"\)\)", body))
        self.assertIn('if not pat and backend_setup.is_azure(self.creds):', body)


if __name__ == "__main__":
    unittest.main()
