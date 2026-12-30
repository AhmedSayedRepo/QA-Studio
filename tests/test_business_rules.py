"""Business rules from a story or a BRD: reading the text, what is sent to the
AI, what is kept of its answer, and how the rules steer the site exploration."""
import csv
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import automation_file_source as F  # noqa: E402
import backend_setup as B  # noqa: E402
import business_rules as R  # noqa: E402
import engine as E  # noqa: E402
import site_explorer as X  # noqa: E402
from test_site_explorer import HOME, S, Driver, case, read, walk  # noqa: E402


class Files(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name

    def path(self, name, data=None):
        p = os.path.join(self.dir, name)
        if data is not None:
            with open(p, "wb") as f:
                f.write(data)
        return p

    def test_word_keeps_paragraphs_and_tables_in_order(self):
        import docx
        d = docx.Document()
        d.add_paragraph("Refunds")
        t = d.add_table(rows=1, cols=2)
        t.cell(0, 0).text, t.cell(0, 1).text = "Limit", "30 days"
        d.add_paragraph("القاعدة الأخيرة")
        d.save(self.path("brd.docx"))
        self.assertEqual(R.read_file(self.path("brd.docx")), "Refunds\nLimit | 30 days\nالقاعدة الأخيرة")

    def test_pdf(self):
        from reportlab.pdfgen import canvas
        c = canvas.Canvas(self.path("brd.pdf"))
        c.drawString(72, 700, "Orders over 500 need approval")
        c.save()
        self.assertIn("Orders over 500 need approval", R.read_file(self.path("brd.pdf")))

    def test_text_in_the_encodings_of_windows(self):
        for data in ("القاعدة".encode("utf-8-sig"), "القاعدة".encode("cp1256"), "القاعدة".encode("utf-16")):
            self.assertEqual(R.read_file(self.path("a.txt", data)), "القاعدة")

    def test_what_cannot_be_read_says_why(self):
        from reportlab.pdfgen import canvas
        c = canvas.Canvas(self.path("scan.pdf"))
        c.showPage()
        c.save()
        for name, data, why in (("a.doc", b"x", "type"), ("a.docx", b"not a zip", "broken"), ("a.pdf", b"nope", "broken"),
                                ("a.txt", b"  \n", "empty"), ("scan.pdf", None, "empty"), ("gone.txt", None, "broken")):
            with self.assertRaises(R.CannotRead) as got:
                R.read_file(self.path(name, data))
            self.assertEqual(got.exception.why, why, name)
        with mock.patch.object(R, "MAX_BYTES", 3), self.assertRaises(R.CannotRead) as got:
            R.read_file(self.path("big.txt", b"12345"))
        self.assertEqual(got.exception.why, "size")


def story(sid, title, description="", criteria=""):
    return types.SimpleNamespace(id=sid, fields={"System.Title": title, "System.Description": description,
                                                 "Microsoft.VSTS.Common.AcceptanceCriteria": criteria})


class Stories(unittest.TestCase):
    def setUp(self):
        self.stories = {"SHOP-1": story("SHOP-1", "Orders", "<p>As a buyer</p>", "<ul><li>One</li><li>Two &amp; three</li></ul>"),
                        "SHOP-2": story("SHOP-2", "Same", "<p>Only text</p>", "<p>Only text</p>")}
        self.asked = []
        ops = types.SimpleNamespace(
            connect=lambda p: None, fetch_stories=lambda ids: [self.stories[i] for i in ids if i in self.stories],
            discover_suites=lambda p, plan, ids, create_missing=True: self.asked.append((plan, ids, create_missing)) or {ids[0]: "s"},
            existing_titles=lambda p, plan, suite: [{"title": "Already there"}])
        p = mock.patch.object(B, "generation_ops", lambda app: ops)
        p.start()
        self.addCleanup(p.stop)
        self.app = types.SimpleNamespace(project="P", creds={"backend": "jira_zephyr"})

    def test_the_text_of_a_story(self):
        docs = R.read_stories(self.app, [{"id": "SHOP-1", "title": "Orders"}, {"id": "SHOP-2", "title": "Same"}])
        self.assertEqual(docs, [("SHOP-1", "Orders\nAs a buyer\nOne\nTwo & three"), ("SHOP-2", "Same\nOnly text")])

    def test_a_story_that_cannot_be_read_is_not_skipped_in_silence(self):
        with self.assertRaises(R.CannotRead) as got:
            R.read_stories(self.app, [{"id": "SHOP-1"}, {"id": "GONE-9"}])
        self.assertEqual((got.exception.why, got.exception.name), ("story", "GONE-9"))

    def test_the_cases_a_story_already_has_are_read_without_creating_anything(self):
        self.assertEqual(R.existing_titles(self.app, [{"id": "SHOP-1", "plan_id": 7}, {"id": "SHOP-2"}]), ["Already there"])
        self.assertEqual(self.asked, [(7, ["SHOP-1"], False)])


class Rules(unittest.TestCase):
    def ask(self, *answers):
        self.prompts, left = [], list(answers)

        def ask(prompt):
            self.prompts.append(prompt)
            return left.pop(0) if left else '{"rules": []}'
        return ask

    def test_rules_name_the_document_they_come_from(self):
        out = R.find_rules([("SHOP-1", "Orders over 500 need approval"), ("BRD.docx", "Refunds")], self.ask(json.dumps({
            "rules": [{"rule": "Orders over 500 need approval", "from": 1}, {"rule": "Refunds take 30 days", "from": "2"},
                      {"rule": "orders over 500 need  approval", "from": 1}, {"rule": "Odd", "from": 9}, {"rule": 5}, "x"],
            "look_for": ["orders", "الطلبات", 7, "a"]})))
        self.assertEqual(out["rules"], [{"rule": "Orders over 500 need approval", "from": "SHOP-1"},
                                        {"rule": "Refunds take 30 days", "from": "BRD.docx"}, {"rule": "Odd", "from": ""}])
        self.assertEqual(out["look_for"], ["orders", "الطلبات"])

    def test_the_rules_about_passwords_and_numbers_are_sent_but_no_secrets(self):
        R.find_rules([("A", "Password: at least 8 characters\nLimit 1000000\nBasic plan\nAsk omar@shop.test\nLogin with S3cretPw!\n"
                            "eyJhbGciOi.eyJzdWIiOi.abcDEF")], self.ask(), hide=("S3cretPw!",))
        sent = self.prompts[0]
        for text in ("Password: at least 8 characters", "Limit 1000000", "Basic plan"):
            self.assertIn(text, sent)
        for text in ("omar@shop.test", "S3cretPw!", "eyJhbGciOi"):
            self.assertNotIn(text, sent)

    def test_a_long_document_is_read_in_parts_and_a_cut_is_told(self):
        text = "\n".join("Rule number %d" % i for i in range(3000))
        out = R.find_rules([("BRD", text)], self.ask())
        self.assertGreater(len(self.prompts), 1)
        self.assertIn("Rule number 2999", self.prompts[-1])
        self.assertFalse(out["cut"])
        with mock.patch.object(R, "MAX_TEXT", 1000):
            self.assertTrue(R.find_rules([("BRD", text)], self.ask())["cut"])

    def test_a_broken_answer_is_no_rules(self):
        self.assertEqual(R.find_rules([("A", "x")], self.ask("sorry"))["rules"], [])


RULES = [{"rule": 'Only orders of the user are listed under "Your orders"', "from": "SHOP-1"},
         {"rule": 'An order over 500 shows "Needs approval"', "from": "BRD.docx"}]


class Steering(unittest.TestCase):
    def test_pages_the_rules_talk_about_come_first(self):
        driver, _ = walk(3, look_for=["lamp", "Contact"])
        self.assertEqual(driver.opened, ["/", "/orders", "/contact"])      # /contact is only linked from /orders
        self.assertEqual(walk(2, look_for=["Pen"])[0].opened, ["/", "/p/1"])
        self.assertEqual(walk(2)[0].opened, ["/", "/orders"])

    def write(self, *cases, **kw):
        self.prompts = []

        def ask(prompt):
            self.prompts.append(prompt)
            return json.dumps({"cases": list(cases)})
        return X.write_cases(walk()[1]["pages"], ask, rules=RULES, **kw)

    def test_a_case_names_its_rule_and_the_rest_are_told(self):
        orders = dict(case("Own orders", HOME, ('Click the "Orders" link', '"Your orders" is shown')), rule=1)
        out = self.write(orders, dict(case("Home", HOME), rule=7), dict(case("Invented", HOME, ('Click the "Approve" link', "")), rule=2))
        self.assertEqual([c["rule"] for c in out["cases"]], ["SHOP-1: " + RULES[0]["rule"], ""])
        self.assertEqual(out["uncovered"], [RULES[1]])                      # its only case used a link nobody saw
        self.assertIn("1. " + RULES[0]["rule"], self.prompts[0])

    def test_a_message_the_rule_gives_needs_no_check(self):
        out = self.write(dict(case("A", ("Open %s/orders" % S, '"Needs approval" is shown')), rule=2),
                         case("B", ("Open %s/" % S, '"Something else" is shown')))
        self.assertEqual([c["check"] for c in out["cases"]], [False, True])

    def test_the_file_keeps_the_rule_and_still_loads(self):
        out = self.write(dict(case("Own orders", HOME), rule=1))
        with tempfile.TemporaryDirectory() as d:
            path = X.save(d, out["cases"])
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(F.load_test_cases(path)[0]["title"], "Own orders")
        self.assertEqual(rows[0]["Business Rule"], "SHOP-1: " + RULES[0]["rule"])


if __name__ == "__main__":
    unittest.main()
