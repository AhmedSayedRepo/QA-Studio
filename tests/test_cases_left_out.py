"""One case with a step that has no proven locator ("Continue without it" in the
pause window, or a failed replay) no longer blocks the scripts of the others."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import claude_run  # noqa: E402
import engine as E  # noqa: E402
import log_view  # noqa: E402
import strings  # noqa: E402


def _case(id_, title, **extra):
    intent = {"role": "action", "verb": "click", "target": title + " button", "keywords": [title], "kind": "button", "value": "",
              "from_steps": [1], "inspection_source": "live", "live_locator": {"by": "id", "value": id_.lower(), "verified": True}}
    intent.update(extra)
    return {"id": id_, "title": title, "steps": [{"index": 1, "action": "Press " + title, "expected": ""}],
            "inspection_plan": {"intents": [intent], "page_context": "app", "case_type": "interaction"}}


def _unproven(id_, title):
    return _case(id_, title, inspection_source="guess", live_locator=None, inspection_unresolved=True)


def _pack(*cases, sid="file-gen"):
    return {"story": {"id": sid, "title": "gen"}, "test_cases": list(cases)}


class LeftOut(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir, self.log, self.left = folder.name, [], []
        for name in ("maven_prefetch", "_sync_env_credentials_safe"):
            p = mock.patch.object(E, name)
            p.start()
            self.addCleanup(p.stop)
        import automation_targets
        p = mock.patch.object(automation_targets, "install_dependencies")
        p.start()
        self.addCleanup(p.stop)

    def generate(self, *packs, target="selenium", **kw):
        return E.generate_and_push_selfhealing(self.dir, list(packs), "https://x.example", target=target, left_out=self.left,
                                               cb=lambda m, tone="dim": self.log.append((tone, m)), **kw)

    def scripts(self):
        text = ""
        for folder, dirs, files in os.walk(self.dir):
            dirs[:] = [d for d in dirs if d != "node_modules"]
            for name in files:
                if name.endswith(("Tests.java", ".spec.js", ".cy.js")):
                    with open(os.path.join(folder, name), encoding="utf-8") as f:
                        text += f.read()
        return text

    def test_the_other_cases_get_their_scripts_on_every_framework(self):
        for target in ("selenium", "playwright", "cypress"):
            self.left.clear()
            with tempfile.TemporaryDirectory() as self.dir:
                self.assertTrue(self.generate(_pack(_case("A", "Save"), _unproven("B", "Print"), _case("C", "Close")), target=target))
                text = self.scripts()
                self.assertIn("Save button", text, target)
                self.assertIn("Close button", text, target)
                self.assertNotIn("Print button", text, target)
                self.assertEqual(self.left, ["Print"], target)
                # not recorded as done, so the next run takes it up again
                self.assertEqual(E.classify_selection(self.dir, [_pack(_case("A", "Save"), _unproven("B", "Print"))])[1], ["file-gen"])

    def test_the_log_names_the_case_and_its_step(self):
        self.generate(_pack(_case("A", "Save"), _unproven("B", "Print")))
        lines = [m for tone, m in self.log if tone in ("warn", "err") and "Print" in m]
        self.assertEqual(len(lines), 1, self.log)
        self.assertIn("Print button", lines[0])

    def test_a_script_it_had_before_is_named_too(self):
        self.generate(_pack(_case("A", "Save"), _case("B", "Print")))
        self.log.clear()
        self.generate(_pack(_case("A", "Save"), _unproven("B", "Print")))
        self.assertTrue(any("earlier script" in m and "Print" in m for _, m in self.log), self.log)

    def test_a_case_that_failed_its_replay(self):
        failed = _case("B", "Print", replay_failed="not-found")
        self.assertTrue(self.generate(_pack(_case("A", "Save"), failed)))
        self.assertEqual(self.left, ["Print"])
        self.left.clear()
        self.assertTrue(self.generate(_pack(_case("A", "Save"), failed), allow_unverified=True))
        self.assertEqual(self.left, [])

    def test_a_story_with_no_proven_case_does_not_stop_the_others(self):
        self.assertTrue(self.generate(_pack(_unproven("B", "Print"), sid="1"), _pack(_case("A", "Save"), sid="2")))
        self.assertEqual(self.left, ["Print"])

    def test_nothing_proven_is_still_blocked(self):
        self.assertIsNone(self.generate(_pack(_unproven("B", "Print"))))
        self.assertEqual(self.scripts(), "")

    def test_a_remote_run_names_them_in_its_summary(self):
        def generate(*a, left_out=None, **k):
            left_out.append("Print")
            return ["x"]
        with mock.patch.multiple(E, classify_selection=mock.DEFAULT, explore_and_map=mock.Mock(return_value={"stats": {}}),
                                 write_inspection_screens=mock.DEFAULT, apply_inspection_screens=mock.DEFAULT,
                                 replay_verify=mock.Mock(return_value=None), write_verification_report=mock.DEFAULT,
                                 apply_run_browsers=mock.DEFAULT, apply_run_device=mock.DEFAULT,
                                 generate_and_push_selfhealing=generate):
            res = E.run_automation_pipeline(self.dir, [_pack(_case("A", "Save"), _unproven("B", "Print"))], {"site_url": "https://x.io"})
        self.assertEqual(res["status"], "generated")
        self.assertIn("Print", res["summary"])


class Banner(unittest.TestCase):
    def test_it_warns_and_names_the_cases_in_every_language(self):
        self.assertEqual(log_view.banner_tone("partly"), "warn")
        self.assertIn("without", claude_run._ENDS["partly"])
        self.addCleanup(strings.set_ui_lang, strings.UI_LANG)
        seen = set()
        for lang in ("en", "ar", "fr", "tr", "es", "de", "nl"):
            strings.set_ui_lang(lang)
            text = strings.t("auto_result_partly", detail="Print")
            self.assertIn("Print", text)
            seen.add(text)
        self.assertEqual(len(seen), 7)

    def test_many_names_are_cut(self):
        self.assertEqual(E.names_in_short(["A", "B"]), "A, B")
        self.assertEqual(E.names_in_short(["A", "B", "C", "D", "E"]), "A, B, C, +2")


if __name__ == "__main__":
    unittest.main()
