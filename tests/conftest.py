"""Keep the test suite away from the real user's settings.

store.py, mobile_prefs.py, auth_supabase.py and friends keep their files in
~/.qa_tool (platform_caps.app_data_dir). Several tests build a QAStudio /
login screen and exercise code that calls store.save(), so running
`pytest tests` on a developer PC overwrote the REAL credentials file: saved
logins and the "walkthrough done" flag vanished and the app reopened the
walkthrough and asked for credentials again.

This file runs before any test module is imported, so it points the home
folder at a throwaway directory first. At the end it checks that the real
~/.qa_tool was not touched, and fails loudly if a test still escaped.
"""
import os
import shutil
import tempfile

import pytest

_REAL_DATA_DIR = os.path.join(os.path.expanduser("~"), ".qa_tool")


def _snapshot(path):
    snap = {}
    try:
        for name in os.listdir(path):
            full = os.path.join(path, name)
            if os.path.isfile(full):
                st = os.stat(full)
                snap[name] = (st.st_size, st.st_mtime_ns)
    except OSError:
        pass
    return snap


_BEFORE = _snapshot(_REAL_DATA_DIR)
_TEST_HOME = tempfile.mkdtemp(prefix="qa_studio_tests_home_")
for _var in ("USERPROFILE", "HOME"):
    if _var in os.environ:
        os.environ["QA_REAL_" + _var] = os.environ[_var]    # for a real browser: real_home.py
    os.environ[_var] = _TEST_HOME
# app_data_dir() prefers this when set; never let it point at real storage.
os.environ.pop("FLET_APP_STORAGE_DATA", None)


@pytest.fixture(scope="session", autouse=True)
def _real_settings_untouched():
    yield
    after = _snapshot(_REAL_DATA_DIR)
    changed = sorted(n for n in set(_BEFORE) | set(after)
                     if _BEFORE.get(n) != after.get(n)
                     and not n.endswith((".log", ".json.bak")))
    shutil.rmtree(_TEST_HOME, ignore_errors=True)
    assert not changed, ("tests modified the real settings folder "
                         f"{_REAL_DATA_DIR}: {changed}")


@pytest.fixture(autouse=True)
def _no_price_download(monkeypatch):
    """An app built in a test starts ai_prices' daily download in the
    background; prices that arrive mid-run would change what tests see."""
    import ai_prices

    def offline(*_a, **_k):
        raise OSError("no price download in tests")
    monkeypatch.setattr(ai_prices, "_download", offline)
