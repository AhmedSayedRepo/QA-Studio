"""Faults found while 50b0e8c was checked on a real PC."""
import types
import unittest
from unittest import mock

import flet as ft

import audit_screen
import automation_targets as A
import engine as E
import main
import regression as R
import strings
import test_plan_screens_and_files as P

LANGS = P.LANGS


class CypressAccount(unittest.TestCase):
    def spec(self, *actions):
        case = {"title": "Orders", "bucket": 3, "intents": [
            {"role": "action", "verb": v, "target": "Orders", "value": x, "keywords": ["orders"]} for v, x in actions]}
        return A._cy_spec({"id": "S1", "title": "Orders"}, [case], E._seed_locator_for_intent, {})[0]

    def test_the_sign_in_form_may_appear_late(self):
        js = A._CY_HEALER_JS
        body = js[js.index("Cypress.Commands.add('openAppHome'"):js.index("Cypress.Commands.add('loginSession'")]
        self.assertIn("whenLoginForm(", body)

    def test_a_case_that_opens_its_own_page_is_checked_too(self):
        spec = self.spec(("navigate", "https://demo.test/orders"), ("click", ""))
        self.assertNotIn("openAppHome", spec)
        self.assertEqual(spec.count("needAccountAt("), 1)
        self.assertLess(spec.index('cy.visit("https://demo.test/orders")'), spec.index('cy.needAccountAt("https://demo.test/orders")'))
        self.assertLess(spec.index("needAccountAt("), spec.index('"click"'))

    def test_other_cases_need_no_such_check(self):
        self.assertNotIn("needAccountAt", self.spec(("click", "")))


class Audit(unittest.TestCase):
    def test_a_sender_event_takes_its_name_from_the_directory(self):
        app = types.SimpleNamespace(_orgs_list=[{"id": "o1", "name": "Demo Org"}],
                                    _audit_rows=[{"org_id": "o1", "_kind": "sender"}, {"org_id": "o2"},
                                                 {"org_id": "o1", "org_name": "Own name"}])
        audit_screen._name_organizations(app)
        self.assertEqual([audit_screen._organization(r) for r in app._audit_rows],
                         ["Demo Org", strings.t("audit_organization_unavailable"), "Own name"])

    def screen(self, org=""):
        app = types.SimpleNamespace(
            user={"role": "SuperAdmin"}, active="audit", _audit_rows=[{"org_id": "o1", "_kind": "sender", "action": "email_settings_saved"}],
            _audit_org_id=org, _orgs_list=None, page=mock.MagicMock(), can=lambda *a: True, ui_safe=lambda f: f(),
            shell=lambda title, sub, body, **k: body, render=mock.Mock(), _toast=mock.Mock())
        for p in (mock.patch.object(audit_screen.auth, "configured", lambda: True),
                  mock.patch.object(audit_screen.auth, "is_super_admin", lambda u: True),
                  mock.patch("orgs_screen._load", lambda app, force=False: None)):
            p.start()
            self.addCleanup(p.stop)
        audit_screen._init(app)
        app._audit_filters["period"] = ""
        return app, audit_screen.screen(app)

    def picker(self, root):
        return next(c for c in P.walk(root) if isinstance(c, ft.Dropdown) and c.tooltip == strings.t("audit_tip_org"))

    def test_the_picker_opens_on_all_organizations(self):
        app, root = self.screen()
        pick = self.picker(root)
        self.assertTrue(pick.value)
        self.assertEqual(next(o.text for o in pick.options if o.key == pick.value), strings.t("audit_all_orgs"))
        app._orgs_list = [{"id": "o1", "name": "Demo Org"}]
        app._audit_refresh_directory()
        self.assertEqual(next(o.text for o in pick.options if o.key == pick.value), strings.t("audit_all_orgs"))
        self.assertTrue(any("Demo Org" in t for t in P.texts(root)), "the events keep no name after the directory came")
        with mock.patch.object(audit_screen, "_load") as load:
            pick.on_select(types.SimpleNamespace(control=pick))
        self.assertEqual(load.call_args[0][1], "")


class Plans(P.Plans):
    def head(self, ws):
        return {ws.cell(r, 1).value: ws.cell(r, 2).value for r in range(1, 9)}

    def test_a_sprint_is_called_sprint(self):
        head = self.head(self.sheet())
        self.assertEqual(head.get("Sprint"), "Sprint 1")
        self.assertNotIn("Test plan", head)
        import docx
        doc = docx.Document(R.export_docx(self.app()))
        labels = [row.cells[0].text for row in doc.tables[0].rows]
        self.assertIn("Sprint", labels)
        self.assertNotIn("Test plan", labels)

    def test_a_jira_plan_keeps_its_name(self):
        app = self.app(mode="existing")
        app._plans = [{"id": "7208361", "name": "Release checks"}]      # Zephyr ids are text
        self.assertEqual(R._plan_entry(app, "7208361"), {"id": 7208361, "name": "Release checks"})
        app._reg_plans_selected = [{"id": 7208361, "name": "7208361"}]    # ticked before the names came
        self.assertEqual(R.plan_payload(app)["plan_name"], "Release checks")

    def test_no_feature_follows_the_app_language(self):
        said = {}
        for lang in LANGS:
            strings.set_ui_lang(lang)
            said[lang] = strings.t("reg_no_feature")
        self.assertEqual(len(set(said.values())), len(LANGS))
        strings.set_ui_lang("ar")
        app = self.app(mode="existing")
        app._reg_selected_rows[1]["feature_name"] = app._reg_selected_rows[1]["feature_id"] = None
        shown = P.texts(R.screen(app))
        self.assertTrue(any(said["ar"] in t for t in shown))
        self.assertFalse(any("No Feature" in t for t in shown))

    def test_the_priority_heading_has_room(self):
        strings.set_ui_lang("ar")
        root = R.screen(self.app(mode="existing"))
        cells = [c for c in P.walk(root) if isinstance(c, ft.Container) and isinstance(c.content, ft.Text)
                 and c.content.value == strings.t("reg_col_pri")]
        self.assertTrue(cells)
        self.assertGreaterEqual(cells[0].width, 68)


class Rail(unittest.TestCase):
    def test_settings_is_marked_only_while_it_is_open(self):
        app = mock.MagicMock()
        app.can = lambda *a: True
        marked = {}
        for screen in ("settings", "setup"):
            app.active = screen
            first = main.QAStudio._rail_links(app)[0]
            marked[screen] = first.bgcolor
        self.assertNotEqual(marked["settings"], marked["setup"])

    def test_the_kept_rail_draws_its_links_again(self):
        import inspect
        kept = inspect.getsource(main.QAStudio.rail).split("return self._desktop_rail")[0]
        self.assertIn("self._rail_links()", kept)
