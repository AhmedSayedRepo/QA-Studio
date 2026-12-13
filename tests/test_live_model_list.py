"""The Setup model dropdown fetches each provider's live model list, caches it
on disk, and when the fetch fails it says WHY instead of silently showing an
old hardcoded list."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    _requests = types.ModuleType("requests")
    _adapters = types.ModuleType("requests.adapters")
    _adapters.HTTPAdapter = object
    _requests.adapters = _adapters
    sys.modules["requests"] = _requests
    sys.modules["requests.adapters"] = _adapters

import engine
import strings


class _HTTPErr(Exception):
    def __init__(self, status):
        super().__init__("HTTP %d from provider" % status)
        self.status_code = status


class LiveModelListTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        path = os.path.join(self._tmp.name, "models_cache.json")
        self._p = mock.patch.object(engine, "_models_cache_path", lambda: path)
        self._p.start()
        engine._MODELS_LAST_ERROR.clear()

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def _openai(self, payload=None, exc=None):
        def fake(base_url, key, timeout=15):
            if exc:
                raise exc
            return engine._ids_newest_first(payload, "created")
        return mock.patch.object(engine, "_openai_compat_models_http", fake)

    def test_live_list_is_newest_first_and_filters_non_chat(self):
        data = [{"id": "gpt-4o", "created": 100}, {"id": "gpt-6.2-sol", "created": 300},
                {"id": "text-embedding-3-large", "created": 400},
                {"id": "gpt-realtime-2.1", "created": 350},
                {"id": "gpt-5.5", "created": 200}]
        with self._openai(data):
            models, src = engine.list_models("openai", api_key="sk-a", force=True)
        self.assertEqual(src, "live")
        self.assertEqual(models, ["gpt-6.2-sol", "gpt-5.5", "gpt-4o"])
        self.assertEqual(engine.models_fetch_error("openai"), "")

    def test_success_is_cached_and_reused_without_network(self):
        with self._openai([{"id": "gpt-6.2-sol", "created": 1}]):
            engine.list_models("openai", api_key="sk-a", force=True)
        with self._openai(exc=AssertionError("network must not be called")):
            models, src = engine.list_models("openai", api_key="sk-a")
        self.assertEqual((models, src), (["gpt-6.2-sol"], "cached"))
        self.assertEqual(engine.cached_models("openai", api_key="sk-a"), ["gpt-6.2-sol"])

    def test_cache_is_per_key_and_does_not_store_the_key(self):
        with self._openai([{"id": "gpt-6.2-sol", "created": 1}]):
            engine.list_models("openai", api_key="sk-secret-a", force=True)
        self.assertIsNone(engine.cached_models("openai", api_key="sk-other"))
        with open(engine._models_cache_path(), encoding="utf-8") as f:
            self.assertNotIn("sk-secret-a", f.read())

    def test_forbidden_key_falls_back_and_reports_reason(self):
        with self._openai(exc=_HTTPErr(403)):
            models, src = engine.list_models("openai", api_key="sk-a", force=True)
        self.assertEqual(src, "static")
        self.assertEqual(models, engine.STATIC_MODELS["openai"])
        self.assertEqual(engine.models_fetch_error("openai"), "forbidden")

    def test_failed_refresh_keeps_last_live_list(self):
        with self._openai([{"id": "gpt-6.2-sol", "created": 1}]):
            engine.list_models("openai", api_key="sk-a", force=True)
        with self._openai(exc=_HTTPErr(401)):
            models, src = engine.list_models("openai", api_key="sk-a", force=True)
        self.assertEqual((models, src), (["gpt-6.2-sol"], "cached"))
        self.assertEqual(engine.models_fetch_error("openai"), "auth")

    def test_no_key_is_reported(self):
        models, src = engine.list_models("anthropic", api_key="your-anthropic-key-here",
                                         force=True)
        self.assertEqual(src, "static")
        self.assertEqual(engine.models_fetch_error("anthropic"), "no_key")

    def test_fallback_lists_drop_shut_down_models(self):
        for gone in ("o4-mini", "o3", "gpt-5", "gpt-5-mini", "gpt-4o-mini"):
            self.assertNotIn(gone, engine.STATIC_MODELS["openai"])
        for gone in ("claude-3-7-sonnet-latest", "claude-3-5-sonnet-latest"):
            self.assertNotIn(gone, engine.STATIC_MODELS["anthropic"])


class ModelStatusStringsTests(unittest.TestCase):
    KEYS = ("au_models_live", "au_models_cached", "au_models_fallback",
            "au_models_checking", "au_models_refresh", "au_models_err_auth",
            "au_models_err_forbidden", "au_models_err_network", "au_models_err_timeout",
            "au_models_err_rate_limit", "au_models_err_credit", "au_models_err_empty",
            "au_models_err_no_key", "au_models_err_http", "au_models_err_error")

    def test_every_language_has_the_status_strings(self):
        for lang in ("en", "ar", "fr", "tr", "es", "de", "nl"):
            for k in self.KEYS:
                self.assertTrue(strings._STRINGS[lang].get(k), (lang, k))


if __name__ == "__main__":
    unittest.main()
