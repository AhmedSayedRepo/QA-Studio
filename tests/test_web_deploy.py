"""deploy/web stays in step with the desktop app's pinned dependencies."""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pins(path):
    out = {}
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if "==" in line and not line.startswith("#") and ";" not in line:
                name, version = line.split("==")
                out[name.lower()] = version
    return out


class WebRequirements(unittest.TestCase):
    def test_same_versions_as_the_desktop_app(self):
        app = pins(os.path.join(ROOT, "requirements.txt"))
        web = pins(os.path.join(ROOT, "deploy", "web", "requirements.txt"))
        self.assertEqual(web.pop("flet-web"), app["flet"])
        web.pop("fastapi")              # web server only
        web.pop("uvicorn[standard]")
        self.assertEqual({k: v for k, v in web.items() if app.get(k) != v}, {})


if __name__ == "__main__":
    unittest.main()
