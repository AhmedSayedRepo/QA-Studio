"""The person's own home folder, for the moment that a real browser starts.

conftest.py points the home folder at an empty one. On Windows Chrome then
can't start a session, and Selenium's driver finder leaves its files in the
folder the tests run in."""
import contextlib
import os
from unittest import mock


@contextlib.contextmanager
def real_home():
    with mock.patch.dict(os.environ, {name[len("QA_REAL_"):]: value for name, value in os.environ.items()
                                      if name.startswith("QA_REAL_")}):
        yield
