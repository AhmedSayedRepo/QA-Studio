"""Pick the next version and its release notes for the GitHub release workflows.

Used by .github/workflows/deploy.yml (desktop) and build-apk.yml (Android);
release.bat keeps working on its own.

    python tools/release_prepare.py --published 4.2.1 [--version 4.3.0] [--notes "a | b"]
        Writes VERSION, release_notes.py and strings.py, prints the version.
    python tools/release_prepare.py --print-notes 4.2.2
        Prints that version's English notes as a Markdown list.

--published is what the channel being released already has (the public
VERSION asset for desktop, mobile-version.txt for Android).

Version: VERSION is reused when it is ahead of this channel and the code has
not changed since it was set (the other platform released it, or a failed run
is being repeated). Otherwise the next patch number.

Notes, in the update popup: the prepared draft in PENDING_RELEASE_NOTE_KEYS
(7 languages) if there is one, plus whatever --notes says. With neither, the
commit subjects since the last version. Typed and commit notes are shown with
the same text in all 7 languages (nothing translates them).
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

LANGUAGES = ("en", "ar", "fr", "tr", "es", "de", "nl")
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_SKIP_SUBJECT = re.compile(r"^(release |merge |temporary |(ci|test|tests|docs|chore)(\(|:))", re.I)
_MAX_COMMIT_NOTES = 8


def parse(value):
    m = _VERSION.match(str(value or "").strip())
    return tuple(int(p) for p in m.groups()) if m else None


def fmt(version):
    return "%d.%d.%d" % version


def next_version(current, published, changed, explicit=""):
    """The version to release. Raises ValueError on an unusable input."""
    cur, pub = parse(current), parse(published)
    if cur is None:
        raise ValueError("VERSION is not x.y.z: %r" % current)
    if str(published or "").strip() and pub is None:
        raise ValueError("published version is not x.y.z: %r" % published)
    if str(explicit or "").strip():
        want = parse(explicit)
        if want is None:
            raise ValueError("version must look like 4.3.0, got %r" % explicit)
        if want < cur or (pub and want <= pub):
            raise ValueError("version %s is not newer than what exists (VERSION %s, published %s)"
                             % (fmt(want), fmt(cur), published or "none"))
        return fmt(want)
    if (pub is None or cur > pub) and not changed:
        return fmt(cur)
    base = max(cur, pub or cur)
    return fmt((base[0], base[1], base[2] + 1))


def commit_notes(subjects):
    notes = []
    for subject in subjects:
        subject = subject.strip()
        if subject and not _SKIP_SUBJECT.match(subject) and subject not in notes:
            notes.append(subject)
    return notes[:_MAX_COMMIT_NOTES]


def _git(*args):
    return subprocess.run(["git"] + list(args), cwd=ROOT, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout


def _since_last_version():
    """(code changed since VERSION was last set, commit subjects since then)."""
    base = _git("log", "-1", "--format=%H", "--", "VERSION").strip()
    paths = ("--", ".", ":(exclude).github", ":(exclude)tools", ":(exclude)tests",
             ":(exclude)*.md", ":(exclude).git*", ":(exclude)index.html", ":(exclude)vercel*")
    changed = bool(_git("diff", "--name-only", base, "HEAD", *paths).strip())
    subjects = _git("log", "--no-merges", "--format=%s", base + "..HEAD", *paths).splitlines()
    return changed, subjects


def add_notes(version, texts):
    """Register `texts` as pending release notes, same text in every language."""
    if not texts:
        return
    stem = "upd_note_auto_" + version.replace(".", "_")
    strings_path = ROOT / "strings.py"
    source = strings_path.read_text(encoding="utf-8")
    start = 1
    while '"%s_%d"' % (stem, start) in source:
        start += 1
    notes = {"%s_%d" % (stem, start + i): text for i, text in enumerate(texts)}
    block = ("\n# Release notes written by the release workflow for %s.\n"
             "for _language in %r:\n"
             "    _STRINGS[_language].update(%s)\n"
             % (version, LANGUAGES, json.dumps(notes, ensure_ascii=False)))
    strings_path.write_text(source.rstrip("\n") + "\n" + block, encoding="utf-8")

    notes_path = ROOT / "release_notes.py"
    source = notes_path.read_text(encoding="utf-8")
    pattern = re.compile(r"^PENDING_RELEASE_NOTE_KEYS\s*=\s*(\(.*?\))[ \t]*$", re.M | re.S)
    match = pattern.search(source)
    if not match:
        raise ValueError("PENDING_RELEASE_NOTE_KEYS not found in release_notes.py")
    keys = tuple(ast.literal_eval(match.group(1))) + tuple(notes)
    source = source[:match.start(1)] + repr(keys) + source[match.end(1):]
    notes_path.write_text(source, encoding="utf-8")


def prepare(published, explicit="", typed=""):
    import release_notes

    current = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    changed, subjects = _since_last_version()
    version = next_version(current, published, changed, explicit)

    texts = [t.strip() for t in str(typed or "").split("|") if t.strip()]
    if not texts and not release_notes.PENDING_RELEASE_NOTE_KEYS \
            and not release_notes.exact_keys_for(version):
        texts = commit_notes(subjects)
    add_notes(version, texts)

    stamp = subprocess.run([sys.executable, "-B", str(ROOT / "_stamp_release_notes.py"), version],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    sys.stderr.write(stamp.stdout + stamp.stderr)
    stamp.check_returncode()
    (ROOT / "VERSION").write_text(version, encoding="ascii")
    return version


def notes_markdown(version):
    import release_notes
    import strings

    english = strings._STRINGS["en"]
    return "\n".join("- " + english.get(key, key) for key in release_notes.keys_for(version))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--published", default="")
    parser.add_argument("--version", default="")
    parser.add_argument("--notes", default="")
    parser.add_argument("--print-notes", metavar="VERSION")
    args = parser.parse_args(argv)
    try:
        if args.print_notes:
            print(notes_markdown(args.print_notes))
        else:
            print(prepare(args.published, args.version, args.notes))
    except ValueError as error:
        print("::error::%s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
