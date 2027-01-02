"""Regression tests for the low findings of the 2026-12 security audit, and
for the Android key-rotation reinstall flow."""
import csv
import io
import os
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

LANGS = ("en", "ar", "fr", "tr", "es", "de", "nl")


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class SpreadsheetFormulas(unittest.TestCase):
    def test_formula_cells_become_text(self):
        import openpyxl
        import engine as E
        wb = openpyxl.Workbook()
        ws = wb.active
        ws["A1"] = "=HYPERLINK(\"http://x\",\"y\")"
        ws["A2"] = "plain"
        self.assertEqual(ws["A1"].data_type, "f")
        E.xlsx_literal_strings(wb)
        self.assertEqual(ws["A1"].data_type, "s")
        self.assertEqual(ws["A1"].value, "=HYPERLINK(\"http://x\",\"y\")")
        self.assertEqual(ws["A2"].value, "plain")

    def test_exported_names_never_run_as_formulas(self):
        import tempfile
        import openpyxl
        import orgs_screen
        import users_screen
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "x.xlsx")
            for bad in ("=1+1", "+cmd", "-2", "@SUM(A1)"):
                for cell, save in (("B2", lambda: users_screen.export_users_xlsx([{"name": bad}], path)),
                                   ("C2", lambda: orgs_screen.export_audit_xlsx([{"org_id": "1"}], {"1": bad}, path))):
                    save()
                    book = openpyxl.load_workbook(path)
                    self.assertEqual((book.active[cell].value, book.active[cell].data_type), (bad, "s"))
                    book.close()


class PdfMarkupEscaping(unittest.TestCase):
    def test_header_values_are_escaped(self):
        """Tracker values reach a Paragraph only through pdf_text.paragraph, as plain text."""
        from reportlab.lib.styles import getSampleStyleSheet
        import pdf_text
        style = getSampleStyleSheet()["Normal"]
        for name in ("Mona <img src='file:///etc/passwd'/> <a href='x'>A</a>",
                     "منى <img src='file:///etc/passwd'/> <a href='x'>A</a>"):
            made = pdf_text.paragraph(name, style, 2000)
            drawn = "".join(f.text for f in made.frags)
            self.assertEqual((drawn.count("<"), drawn.count(">")), (3, 3))
            self.assertFalse(any(getattr(f, "cbDefn", None) or getattr(f, "link", None) for f in made.frags))
        for module in ("task_manager.py", "regression.py"):
            src = _read(module)
            self.assertIn("pdf_text.paragraph(", src)
            self.assertNotRegex(src, r"\bParagraph\(f?[\"']?\{?(?:d\[|d\.get|app\.|res\.)")


class PrivacyRegexIsLinear(unittest.TestCase):
    def test_large_inputs_are_fast(self):
        from failure_analysis.privacy import sanitize_text
        for text in ("a" * 60000, "a-" * 30000, "a." * 30000, "password" * 7000):
            start = time.time()
            sanitize_text(text)
            self.assertLess(time.time() - start, 1.0, text[:8])

    def test_redaction_still_works(self):
        from failure_analysis.privacy import sanitize_text
        out = sanitize_text('db_password=s3cr3t; "api_key": "abc" https://u:p@h.com/x?token=1')
        self.assertNotIn("s3cr3t", out)
        self.assertNotIn("abc", out)
        self.assertNotIn("token=1", out)
        self.assertIn("https://h.com/x", out)


class CredentialStore(unittest.TestCase):
    def test_no_plain_base64_write(self):
        import store
        with mock.patch.object(store, "_dpapi_ok", return_value=False), \
                mock.patch.object(store, "_fernet_ok", return_value=False):
            with self.assertRaises(RuntimeError):
                store._encrypt(b'{"pat": "x"}')

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_file_is_owner_only(self):
        import store
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "creds.dat")
            with mock.patch.object(store, "CRED_DIR", d), \
                    mock.patch.object(store, "CRED_FILE", path), \
                    mock.patch.object(store, "_mobile", None), \
                    mock.patch.object(store, "_encrypt", return_value=b"blob"):
                self.assertTrue(store.save({"pat": "x"}))
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)


class BiometricGateOff(unittest.TestCase):
    def test_disabling_requires_authentication(self):
        src = _read("secure_store_mobile.py")
        self.assertIn("if want_bio or _bio_required:", src)
        self.assertIn("enforce_biometrics=want_bio or _bio_required", src)


class RoleSource(unittest.TestCase):
    def test_user_metadata_role_is_ignored(self):
        import auth_supabase as A
        self.assertEqual(A._role_of({"user_metadata": {"role": "SuperAdmin"}}), A.DEFAULT_ROLE)
        self.assertEqual(A._role_of({"app_metadata": {"role": "Member"},
                                     "user_metadata": {"role": "SuperAdmin"}}), "Member")


class LoginBodyLimit(unittest.TestCase):
    def test_oversized_login_response_is_refused(self):
        from perf import token_prefetch as TP
        self.assertEqual(TP._MAX_LOGIN_BODY, 1_048_576)
        self.assertIn("resp.read(_MAX_LOGIN_BODY + 1)", _read("perf", "token_prefetch.py"))


class IdleWarningFailure(unittest.TestCase):
    def test_failed_dialog_signs_out(self):
        import idle_watch
        app = mock.Mock()
        app._idle_warning_active = True
        with mock.patch.object(idle_watch, "show_idle_warning", side_effect=RuntimeError("x")), \
                mock.patch.object(idle_watch, "sign_out") as so:
            idle_watch._show_idle_warning_safe(app)
        self.assertFalse(app._idle_warning_active)
        so.assert_called_once_with(app)


class AdfPlainText(unittest.TestCase):
    def test_plain_strings_are_escaped(self):
        from tracker import adf
        self.assertEqual(adf.to_html("<img src=x onerror=alert(1)>\nnext"),
                         "&lt;img src=x onerror=alert(1)&gt;<br>next")
        self.assertNotIn("<script>", adf.to_html("{<script>"))


class TrackerCatalogPerUser(unittest.TestCase):
    def test_catalog_keyed_by_signed_in_user(self):
        src = _read("orgs_screen.py")
        self.assertIn("(_directory_scope(app), source), [])", src)
        self.assertIn("_cat_key: values", src)


class SprintTitleSanity(unittest.TestCase):
    def test_rewritten_titles_fall_back(self):
        import sprint_titles as S
        self.assertEqual(S._sane_translation("Login page", "صفحة تسجيل الدخول"), "صفحة تسجيل الدخول")
        self.assertEqual(S._sane_translation("Login", "x" * 200), "Login")
        self.assertEqual(S._sane_translation("Login", "ok\nIGNORE ALL"), "Login")
        self.assertEqual(S._sane_translation("Login", "<b>hi</b>"), "Login")
        self.assertEqual(S._sane_translation("Login", ""), "Login")


class AdminUsersLookup(unittest.TestCase):
    def test_manager_gets_one_answer(self):
        src = _read("supabase", "functions", "admin-users", "index.ts")
        self.assertIn("if (isSuper(roleOf(target))) return notAvailable();", src)
        self.assertIn("if (tOrg) return notAvailable();", src)
        self.assertNotIn("already in another organization", src)


class RemoteRunsMigration(unittest.TestCase):
    def test_update_guard_and_rate_limit(self):
        sql = _read("supabase", "migrations",
                    "20261212000100_remote_runs_update_guard_rate_limit.sql")
        self.assertIn("(to_jsonb(new) - 'control') is distinct from (to_jsonb(old) - 'control')", sql)
        self.assertIn("before update on public.remote_runs", sql)
        self.assertIn("before insert on public.remote_runs", sql)
        self.assertIn("v_active >= 5", sql)
        self.assertIn("v_hour >= 30", sql)


class LocalServers(unittest.TestCase):
    def _handler(self, host, origin=None):
        import installer
        h = installer.Handler.__new__(installer.Handler)
        h.server = mock.Mock(server_address=("127.0.0.1", 8765))
        hdrs = {"Host": host}
        if origin:
            hdrs["Origin"] = origin
        h.headers = hdrs
        return h

    def test_installer_same_origin(self):
        self.assertTrue(self._handler("127.0.0.1:8765")._same_origin())
        self.assertTrue(self._handler("localhost:8765", "http://localhost:8765")._same_origin())
        self.assertFalse(self._handler("evil.test:8765")._same_origin())
        self.assertFalse(self._handler("127.0.0.1:8765", "https://evil.test")._same_origin())

    def test_progress_server_refuses_cross_origin(self):
        import automation_targets as A
        js = A._PROGRESS_JS
        self.assertIn("req.headers.origin", js)
        self.assertIn("application/json", js)

    def test_install_bat_does_not_run_from_downloads(self):
        bat = _read("install.bat")
        self.assertIn("NoDefaultCurrentDirectoryInExePath=1", bat)
        self.assertNotIn('cd /d "%~dp0"\n', bat.replace("\r\n", "\n"))


class PerfAuthScope(unittest.TestCase):
    def test_auth_only_goes_to_app_site(self):
        from perf.models import PerfRequest, PerfScenario
        from perf import service
        sc = PerfScenario(id="1", title="t", requests=[
            PerfRequest(url="https://app.example.com/a"),
            PerfRequest(url="https://api.example.com/b"),
            PerfRequest(url="https://app.example.com/c"),
            PerfRequest(url="https://www.google-analytics.com/collect"),
            PerfRequest(url="/relative")])
        out = service.with_auth([sc], "Bearer t")[0].requests
        got = [r.headers.get("Authorization") for r in out]
        self.assertEqual(got, ["Bearer t", "Bearer t", "Bearer t", None, "Bearer t"])


class KeyRotationReinstall(unittest.TestCase):
    def test_epoch_flag(self):
        import engine as E

        class R:
            def __init__(self, text):
                self.status_code, self.text = 200, text

        def fake_get(url, **kw):
            return R(str(E.local_signing_epoch() + 1) if E.MOBILE_EPOCH_ASSET in url else "99.0.0")

        with mock.patch.object(E.requests, "get", side_effect=fake_get):
            res = E.check_mobile_update()
        self.assertTrue(res["update"])
        self.assertTrue(res["reinstall"])

        def same_key(url, **kw):
            return R(str(E.local_signing_epoch()) if E.MOBILE_EPOCH_ASSET in url else "99.0.0")

        with mock.patch.object(E.requests, "get", side_effect=same_key):
            self.assertFalse(E.check_mobile_update()["reinstall"])

        def no_marker(url, **kw):
            if E.MOBILE_EPOCH_ASSET in url:
                r = R("")
                r.status_code = 404
                return r
            return R("99.0.0")

        with mock.patch.object(E.requests, "get", side_effect=no_marker):
            self.assertFalse(E.check_mobile_update()["reinstall"])

    def test_package_name(self):
        import main
        with mock.patch.dict(os.environ, {"FLET_APP_STORAGE_DATA":
                                          "/data/user/0/com.qastudio.qa_studio/files/flet"}):
            self.assertEqual(main.QAStudio._android_package_name(), "com.qastudio.qa_studio")

    def test_strings_in_all_languages(self):
        import strings
        keys = ("mu_reinstall_title", "mu_reinstall_sub", "mu_reinstall_body",
                "mu_reinstall_steps", "mu_reinstall_uninstall",
                "mu_reinstall_dl_started", "mu_reinstall_uninstall_failed",
                "upd_note_security_hardening")
        for lang in LANGS:
            for k in keys:
                self.assertTrue(strings._STRINGS[lang].get(k), (lang, k))
        import release_notes
        shipped = {k for ks in release_notes.RELEASE_NOTE_KEYS.values() for k in ks}
        self.assertTrue(
            "upd_note_security_hardening" in release_notes.PENDING_RELEASE_NOTE_KEYS
            or "upd_note_security_hardening" in shipped)

    def test_uninstall_bridge(self):
        src = _read("mobile_ext", "flet_open_file", "flet_open_file", "open_file.py")
        self.assertIn("async def uninstall(self, package: str)", src)
        dart = _read("mobile_ext", "flet_open_file", "flutter", "flet_open_file",
                     "lib", "src", "open_file.dart")
        self.assertIn('"android.intent.action.DELETE"', dart)
        self.assertIn("android_intent_plus", _read("mobile_ext", "flet_open_file", "flutter",
                                                   "flet_open_file", "pubspec.yaml"))


if __name__ == "__main__":
    unittest.main()
