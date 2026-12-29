"""Rebuild the failure corpus: python tests/failure_corpus/build.py

Generates a Playwright project with the app's own templates, runs cases.spec.js
in it for real, and saves run.json and labels.json here (text only, no pictures).
Needs Node and an installed Playwright Chromium; it only contacts this PC."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import automation_targets as A  # noqa: E402
import engine as E  # noqa: E402
import run_results as R  # noqa: E402

PLAYWRIGHT = "1.63.0"


def main():
    out = tempfile.mkdtemp(prefix="qa-corpus-")
    try:
        A.build_playwright_project(out, [], {"base_url": "http://127.0.0.1/", "login_url": ""},
                                   lambda *a, **k: ("css", "#x", True), E._HARVEST_JS, cb=lambda *a, **k: None)
        for name in ("cases.spec.js", "site.js"):
            shutil.copy(os.path.join(HERE, name), os.path.join(out, "tests", name))
        path = os.path.join(out, "package.json")
        with open(path, encoding="utf-8") as f:
            package = json.load(f)
        package["devDependencies"]["@playwright/test"] = PLAYWRIGHT
        package["scripts"].pop("postinstall", None)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(package, f)
        npm = shutil.which("npm")
        subprocess.run([npm, "install", "--silent", "--no-audit", "--no-fund"], cwd=out, check=True)
        env = dict(os.environ, CI="1", BROWSER="chromium", RETRIES="0", VIDEO="off", PROGRESS="off",
                   OPEN_REPORT="false", CORPUS_LABELS=os.path.join(HERE, "labels.json"))
        subprocess.run([shutil.which("npx"), "playwright", "test", "--workers=1"], cwd=out, env=env,
                       stdout=subprocess.DEVNULL)
        run = R.load(out, "playwright")
        if run is None:
            raise SystemExit("The run wrote no results.")
        real = os.path.realpath(out)
        for t in run["tests"]:
            for key in ("error", "stack"):          # no temp folders or random ports in the saved file
                t[key] = re.sub(r"127\.0\.0\.1:(?!59999)\d+", "127.0.0.1:8080",
                                t[key].replace(real, "").replace(out, ""))
            t.update(screenshot="", duration_ms=0)
        run.update(started_at="", duration_ms=0, env={})
        with open(os.path.join(HERE, "run.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(run, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print(run["totals"])
    finally:
        shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    main()
