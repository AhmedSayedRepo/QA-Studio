"""Setup's organization project scope refetches when you come back to Setup
(a project added in Organizations / access granted in Users shows without a
restart) and keeps the old list visible while reloading."""
import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    "_bbh", os.path.join(ROOT, "tests", "test_back_beta_and_hello.py"))
_bbh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_bbh)


class ScopeRefresh(unittest.TestCase):
    def test_entering_setup_from_elsewhere_invalidates_scope(self):
        out = _bbh._run("""
            Q = main.QAStudio
            app.can_open_screen = lambda s: True
            app._check_mobile_update = lambda: None
            rendered = []
            app.render = lambda *a, **k: rendered.append(1)
            app.goto = Q.goto.__get__(app)
            app.active = 'users'
            app._tenant_project_scope_loaded = True
            try:
                app.goto('setup')
            except Exception:
                pass
            assert app._tenant_project_scope_loaded is False
            app.active = 'setup'
            app._tenant_project_scope_loaded = True
            try:
                app.goto('setup')
            except Exception:
                pass
            assert app._tenant_project_scope_loaded is True   # re-render of Setup itself: no refetch
            print('OK')
        """)
        self.assertIn("OK", out)

    def test_reload_keeps_previous_list_instead_of_spinner(self):
        with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("if loading and not projects and not teams:", src)

    def test_loader_failure_never_leaves_spinner(self):
        out = _bbh._run("""
            import time
            app._tenant_project_scope_org_id = lambda: '4'
            app._bg = lambda fn: fn()
            def boom(org_id): raise RuntimeError('keychain not ready')
            main.auth.get_tenant_overview = boom
            app._tenant_project_scope_loading = False
            app._tenant_project_scope_loaded = False
            app._refresh_tenant_project_scope_cell = lambda: None
            app._load_tenant_project_scope()
            assert app._tenant_project_scope_loading is False
            assert 'keychain' in app._tenant_project_scope_error
            # a load stuck "in flight" for >45 s may be retried
            calls = []
            main.auth.get_tenant_overview = lambda org_id: calls.append(1) or (True, {'projects': [], 'teams': []})
            app._tenant_project_scope_loaded = False
            app._tenant_project_scope_loading = True
            app._tenant_project_scope_started = time.time() - 60
            app._load_tenant_project_scope()
            assert calls and app._tenant_project_scope_loading is False
            app._tenant_project_scope_loaded = False
            app._tenant_project_scope_loading = True
            app._tenant_project_scope_started = time.time()
            app._load_tenant_project_scope()
            assert len(calls) == 1          # a genuinely in-flight load is not doubled
            print('OK')
        """)
        self.assertIn("OK", out)

    def test_sign_in_resets_setup_picks_to_settings_defaults(self):
        out = _bbh._run("""
            app.PREF_DEFAULTS = main.QAStudio.PREF_DEFAULTS
            app.tool, app.case_style, app.run_lang, app.lang = 'titles', 'automation', 'fr', 'fr'
            app.creds = {}                  # nothing explicitly saved in Settings
            app._apply_session_defaults()
            D = app.PREF_DEFAULTS
            assert (app.tool, app.case_style, app.lang, app.run_lang) == (D['tool'], D['case_style'], D['lang'], D['lang'])
            app.creds = {'tool': 'titles', 'case_style': 'automation', 'lang': 'en'}
            app.tool, app.case_style, app.run_lang = 'steps', 'manual', 'de'
            app._apply_session_defaults()
            assert (app.tool, app.case_style, app.lang, app.run_lang) == ('titles', 'automation', 'en', 'en')
            print('OK')
        """)
        self.assertIn("OK", out)


if __name__ == "__main__":
    unittest.main()
