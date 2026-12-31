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
        self.assertEqual(out["uncovered"], [dict(RULES[1], why="unknown", what='"Approve"')])     # its only case used a link nobody saw
        self.assertIn('rule 2 was dropped because of this: "\\"Approve\\""', self.prompts[1])
        self.assertIn("1. " + RULES[0]["rule"], self.prompts[0])

    SEND = dict(case("Approval", ("Open %s/contact" % S, ""), ('Click the "Send" button', '"Needs approval" is shown')), rule=2)

    def why(self, *answers, **kw):
        """The reason given for rule 2, and how often the AI was asked."""
        self.prompts, answers = [], list(answers)

        def ask(prompt):
            self.prompts.append(prompt)
            return json.dumps(answers.pop(0) if answers else {"cases": []})
        out = X.write_cases(walk()[1]["pages"], ask, rules=RULES, **kw)
        return {r["rule"]: r["why"] for r in out["uncovered"]}.get(RULES[1]["rule"]), len(self.prompts), out

    def test_a_rule_that_needs_a_button_says_so_and_gets_its_case_with_the_option(self):
        orders = dict(case("Own orders", HOME, ('Click the "Orders" link', '"Your orders" is shown')), rule=1)
        self.assertEqual(self.why({"cases": [orders, self.SEND]})[:2], ("form", 1))         # the AI tried, not allowed
        self.assertEqual(self.why({"cases": [orders], "skipped": [{"rule": 2, "why": "form"}]})[:2], ("form", 1))
        self.assertIsNone(self.why({"cases": [orders, self.SEND]}, forms=True)[0])

    def test_rules_left_without_a_reason_are_asked_about_once_more(self):
        orders = dict(case("Own orders", HOME, ('Click the "Orders" link', '"Your orders" is shown')), rule=1)
        why, asked, out = self.why({"cases": [orders]}, {"cases": [self.SEND]}, forms=True)
        self.assertEqual((why, asked, len(out["cases"])), (None, 2, 2))
        self.assertIn("2. " + RULES[1]["rule"], self.prompts[1])
        self.assertNotIn("1. " + RULES[0]["rule"], self.prompts[1])
        self.assertEqual(self.why({"cases": [orders]})[:2], ("", 2))

    def test_a_rule_that_is_not_on_the_pages(self):
        skipped = {"cases": [], "skipped": [{"rule": 1, "why": "page"}, {"rule": "2", "why": "page"}, {"rule": 9, "why": "page"}, 5]}
        self.assertEqual(self.why(skipped)[:2], ("page", 1))

    def test_a_repeat_of_a_kept_case_covers_its_rule_too(self):
        steps = (HOME, ('Click the "Orders" link', '"Your orders" is shown, and "Needs approval" is shown'))
        self.assertIsNone(self.why({"cases": [dict(case("A", *steps), rule=1), dict(case("Other words", *steps), rule=2)]})[0])

    def test_the_notes_page_of_the_trial_covers_its_three_rules(self):
        """One page, two buttons outside a form, a message that shows only after a press."""
        page = {"url": S + "/", "title": "Notes", "headings": ["My notes"], "menu": [], "links": [], "forms": [], "buttons": ["Add note", "Help"]}
        rules = [{"rule": r, "from": "BRD.docx"} for r in (
            'The page heading is "My notes"', 'After pressing "Add note" the page shows "Note saved"', '"Note saved" is not shown before "Add note" is pressed')]
        opened, press = "Open %s/" % S, 'Click the "Add note" button'
        cases = [dict(case("Heading", (opened, '"My notes" is shown')), rule=1), dict(case("Saving a note", (opened, ""), (press, '"Note saved" is shown')), rule=2),
                 dict(case("No message at first", (opened, '"Note saved" is not visible')), rule=3)]
        prompts = []
        out = X.write_cases([page], lambda p: prompts.append(p) or json.dumps({"cases": cases, "skipped": []}), rules=rules, forms=True)
        self.assertEqual((len(out["cases"]), out["repeated"], out["uncovered"], len(prompts)), (3, 0, [], 1))
        self.assertEqual([c["check"] for c in out["cases"]], [False] * 3)
        self.assertIn("at least one case for every rule", prompts[0])
        self.assertIn('Click the "Name" button', prompts[0])

    NOTES = {"url": S + "/", "title": "Notes", "headings": ["My notes"], "menu": [], "links": [], "forms": [], "buttons": ["Add note", "Help"]}
    OPENED, ADD, HELP = "Open %s/" % S, 'Click the "Add note" button', 'Click the "Help" button'

    def notes(self, *steps, forms=True):
        return X.write_cases([self.NOTES], lambda p: json.dumps({"cases": [dict(case("A", *steps), rule=1)]}), rules=[{"rule": "r", "from": "BRD.pdf"}], forms=forms)

    def test_a_step_that_only_looks_does_not_cost_the_case(self):
        """The PDF of the trial: two of its three rules lost their case to such a step."""
        gone, shown = '"Note saved" is not visible', '"How can we help?" is shown'
        for steps, kept in (
                (((self.OPENED, ""), ("Observe the page without signing in", '"Help" is shown')), [(self.OPENED, '"Help" is shown')]),
                (((self.OPENED, '"My notes" is shown'), ("Observe the page without signing in", '"Help" is shown')), None),
                (((self.OPENED, '"Help" is shown'), ("Look at the page", "")), [(self.OPENED, '"Help" is shown')]),
                (((self.OPENED + " without signing in", '"Help" is shown'),), None),
                (((self.OPENED, ""), (self.ADD, ""), (self.HELP, shown), ("Check that " + gone, gone)), None),
                (((self.OPENED, ""), (self.HELP, ""), ("Verify that " + gone, "")), [(self.OPENED, ""), (self.HELP, gone)]),
                (((self.OPENED, ""), (self.HELP, shown), ("Check if " + gone, "")), [(self.OPENED, ""), (self.HELP, shown), ("Check if " + gone, gone)])):
            out = self.notes(*steps)
            self.assertEqual((len(out["cases"]), out["uncovered"]), (1, []), steps)
            self.assertEqual([(s["action"], s["expected"]) for s in out["cases"][0]["steps"]], list(kept or steps))

    def test_what_made_a_case_unusable_is_named(self):
        for step, why, what in (('Click the "Export" button', "unknown", '"Export"'), ("Wait an hour", "step", "Wait an hour"),
                                ("Open %s/export" % S, "unknown", S + "/export"), (self.OPENED + " and press Help", "step", self.OPENED + " and press Help"),
                                ("Check the page and click Delete", "step", "Check the page and click Delete"), ('Click Help', "step", "Click Help")):
            out = self.notes((self.OPENED, ""), (step, ""))
            self.assertEqual([(r["why"], r["what"]) for r in out["uncovered"]], [(why, what)], step)
            self.assertEqual((out["cases"], out["misfits"]), ([], []))         # said once, under its rule

    def test_a_check_box_is_still_ticked_and_a_look_is_no_way_around_the_option(self):
        page = dict(self.NOTES, forms=[{"fields": [{"label": "I agree", "type": "checkbox"}], "buttons": ["Send"]}])
        tick = case("A", (self.OPENED, ""), ('Check the "I agree" checkbox', '"I agree" is ticked'))
        ask = lambda p: json.dumps({"cases": [tick]})
        self.assertEqual(X.write_cases([page], ask, forms=True)["cases"][0]["steps"], tick["steps"])
        out = X.write_cases([page], ask)
        self.assertEqual((out["cases"], [m["why"] for m in out["misfits"]]), ([], ["form"]))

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


class ExploringAgain(unittest.TestCase):
    """What the trial on the notes page showed: the PDF explored a second time."""
    PAGE = Steering.NOTES
    OPENED, ADD, HELP = Steering.OPENED, Steering.ADD, Steering.HELP
    RULES = [{"rule": r, "from": "BRD.pdf"} for r in (
        'The page must offer a "Help" button to every visitor, without signing in.',
        'After the user presses "Help", the page must show "How can we help?".',
        'Pressing "Help" after "Add note" must replace "Note saved" with "How can we help?".')]
    BUTTON = dict(case("Help is there", (OPENED, '"Help" is shown')), rule=1)
    ANSWER = dict(case("Help answers", (OPENED, '"Add note" button is visible'), (HELP, '"How can we help?" is shown')), rule=2)
    HALF = dict(case("Help replaces the message", (OPENED, ""), (ADD, '"Note saved" is shown'), (HELP, '"Note saved" is not visible')), rule=3)
    WHOLE = dict(case("Help replaces the message", (OPENED, ""), (ADD, '"Note saved" is shown'), (HELP, '"How can we help?" is shown'),
                      ('Check that "Note saved" is not visible', '"Note saved" is not visible')), rule=3)

    def write(self, *answers, rules=None, **kw):
        self.prompts, answers = [], list(answers)

        def ask(prompt):
            self.prompts.append(prompt)
            return json.dumps(answers.pop(0) if answers else {"cases": []}, ensure_ascii=False)
        return X.write_cases([self.PAGE], ask, rules=rules or self.RULES, forms=True, **kw)

    def saved(self, *cases):
        """These cases saved by an exploration, and read again."""
        out = self.write({"cases": list(cases)})
        with tempfile.TemporaryDirectory() as d:
            return X.cases_of(X.save(d, out["cases"]))

    def left(self, out):
        return [(self.RULES.index({k: r[k] for k in ("rule", "from")}) + 1, r["why"], r["what"]) for r in out["uncovered"]]

    def test_rules_of_the_saved_file_stay_covered(self):
        saved = self.saved(self.BUTTON, self.ANSWER, self.WHOLE)
        out = self.write(saved=saved)                       # the AI repeats nothing, as it is told
        self.assertEqual((self.left(out), out["cases"], out["in_file"], len(self.prompts)), ([], [], 3, 1))
        self.assertNotIn("BUSINESS RULES", self.prompts[0])
        self.assertIn("- Help answers", self.prompts[0])

    def test_only_the_rule_that_is_missing_is_asked_for(self):
        out = self.write({"cases": [self.BUTTON]}, saved=self.saved(self.ANSWER, self.WHOLE))
        self.assertEqual((self.left(out), [c["title"] for c in out["cases"]], out["in_file"]), ([], ["Help is there"], 2))
        self.assertTrue(out["add"])
        self.assertNotIn("2. " + self.RULES[1]["rule"], self.prompts[0])
        with tempfile.TemporaryDirectory() as d:            # the file has them all, with their rules
            path = X.save(d, self.write({"cases": [self.ANSWER, self.WHOLE]})["cases"])
            again = X.cases_of(X.add_to(path, out["cases"]))
        self.assertEqual([(c["id"], c["title"]) for c in again], [("SITE-1", "Help answers"), ("SITE-2", "Help replaces the message"), ("SITE-3", "Help is there")])
        self.assertEqual((self.left(self.write(saved=again))), [])

    def test_a_rule_in_other_words_is_covered_when_the_ai_names_the_saved_case(self):
        rules = [dict(self.RULES[1], rule='A press on "Help" brings up "How can we help?"')]
        says = {"cases": [], "skipped": [{"rule": 1, "why": "exists", "case": "Help answers"}]}
        self.assertEqual(self.write(says, rules=rules, saved=self.saved(self.ANSWER))["uncovered"], [])
        # Named, but it doesn't check that rule; and a case nobody has.
        for title, rule, why, what in (("Help is there", rules[0]["rule"], "part", '"How can we help?"'), ("Invented", rules[0]["rule"], "", "")):
            says["skipped"][0]["case"] = title
            out = self.write(says, says, rules=[{"rule": rule, "from": "BRD.pdf"}], saved=self.saved(self.BUTTON))
            self.assertEqual([(r["why"], r["what"]) for r in out["uncovered"]], [(why, what)], title)
        # Of a case in the tracker only the title is known.
        says["skipped"][0]["case"] = "help answers"
        out = self.write(says, rules=rules, existing=["Help answers"])
        self.assertEqual([(r["why"], r["what"]) for r in out["uncovered"]], [("exists", "Help answers")])

    def test_the_opposite_rule_is_another_rule(self):
        shown, hidden = ({"rule": '"Help" is %sshown on the page of notes that every user of the product opens first' % n, "from": "BRD.pdf"} for n in ("", "not "))
        out = self.write({"cases": [self.BUTTON]}, rules=[shown])
        with tempfile.TemporaryDirectory() as d:
            saved = X.cases_of(X.save(d, out["cases"]))
        self.assertEqual(self.write(rules=[shown], saved=saved)["uncovered"], [])
        self.assertEqual(len(self.write(rules=[hidden], saved=saved)["uncovered"]), 1)

    def test_another_file_is_left_alone(self):
        out = self.write({"cases": [self.BUTTON]}, saved=[{"title": "Mine", "steps": case("Mine", HOME)["steps"], "rule": "", "source": ""}])
        self.assertEqual((out["in_file"], out["add"]), (0, False))

    def test_a_rule_left_out_in_silence_is_asked_for_in_plain_words(self):
        out = self.write({"cases": [self.ANSWER, self.WHOLE]}, {"cases": [self.BUTTON]}, saved=self.saved(self.ANSWER))
        self.assertEqual(self.left(out), [])
        self.assertIn("also when EXISTING has a similar title", self.prompts[1])
        self.assertIn('Open <full URL>, and expect "Name" is shown', self.prompts[1])

    def test_the_reason_the_ai_gives_is_told(self):
        says = {"cases": [self.ANSWER, self.WHOLE], "skipped": [{"rule": 1, "why": "other", "reason": "The account is\nalready signed in."}]}
        out = self.write(says, says)
        self.assertEqual((self.left(out), len(self.prompts)), ([(1, "other", "The account is already signed in.")], 2))

    def test_the_ai_knows_whether_anyone_is_signed_in(self):
        self.write({"cases": []}, signed_in=False)
        self.assertIn("Nobody is signed in", self.prompts[0])
        self.assertNotIn("already signed in", self.prompts[0])
        self.write({"cases": []})
        self.assertIn("without signing in.", self.prompts[0])

    def test_a_rule_is_covered_when_all_it_names_is_checked(self):
        out = self.write({"cases": [self.BUTTON, self.ANSWER, self.HALF]})
        self.assertEqual((self.left(out), len(out["cases"])), ([(3, "part", '"How can we help?"')], 3))     # the case is kept
        self.assertIn('Your case for rule 3 leaves out "How can we help?"', self.prompts[1])
        out = self.write({"cases": [self.BUTTON, self.ANSWER, self.HALF]}, {"cases": [self.WHOLE]})
        self.assertEqual((self.left(out), len(out["cases"]), out["cases"][-1]["steps"]), ([], 3, self.WHOLE["steps"]))      # instead of the half one

    SHOWS = dict(case("Help replaces the message", (OPENED, ""), (ADD, '"Note saved" is shown'), (HELP, '"How can we help?" is shown')), rule=3)

    def test_a_message_that_goes_away_must_be_checked_as_gone(self):
        """Showing both messages says nothing about the first one being replaced."""
        out = self.write({"cases": [self.BUTTON, self.ANSWER, self.SHOWS]})
        self.assertEqual((self.left(out), len(out["cases"])), ([(3, "gone", '"Note saved"')], 3))       # the case is kept
        self.assertIn('Your case for rule 3 never checks that "Note saved" is gone', self.prompts[1])
        out = self.write({"cases": [self.BUTTON, self.ANSWER, self.SHOWS]}, {"cases": [self.WHOLE]})
        self.assertEqual((self.left(out), len(out["cases"]), out["cases"][-1]["steps"]), ([], 3, self.WHOLE["steps"]))
        with tempfile.TemporaryDirectory() as d:            # also for a file saved before this was checked
            path = X.save(d, self.write({"cases": [self.SHOWS, self.BUTTON, self.ANSWER]})["cases"])
            out = self.write({"cases": [self.WHOLE]}, saved=X.cases_of(path))
            self.assertEqual((self.left(out), out["in_file"], len(X.cases_of(X.add_to(path, out["cases"])))), ([], 2, 3))

    def test_which_rules_say_that_something_goes_away(self):
        names = X._Names([self.PAGE])
        for rule in ('Pressing "Help" must replace the message "Saved" with "Hi".', '"Hi" replaces "Saved".', '"Saved" is replaced by "Hi".',
                     'After "Help", "Saved" disappears.', '"Saved" must no longer be visible.', '"Saved" is not shown before "Help" is pressed.',
                     'The "Saved" message should not appear.', 'The page must never show "Saved".', "The page doesn't show \u201cSaved\u201d.",
                     'The page must hide "Saved".', 'The page offers no "Saved" button.', 'The page shows "Hi" instead of "Saved".',
                     'تختفي رسالة "Saved" بعد الضغط على "Help".', 'رسالة "Saved" لا تظهر للزائر.', 'يجب ألا تظهر رسالة "Saved".',
                     'يتم استبدال "Saved" بـ "Hi".', 'تظهر "Hi" بدلاً من "Saved".'):
            self.assertEqual(names.goes(rule), ["Saved"], rule)
        for rule in ('After "Help", the page must show "Saved".', 'The page must not show an error after "Saved" is pressed.',
                     '"Saved" is shown and the page must not reload.', 'The user presses "Yes" instead of "Saved".', 'The user must not leave "Saved" empty.',
                     '"Save" is replaced by "Saved".', 'Only "Saved" is shown.', 'يجب أن تظهر رسالة "Saved" بعد الضغط على "Help".',
                     'لا تتم إعادة تحميل الصفحة وتظهر "Saved".'):
            self.assertEqual(names.goes(rule), [], rule)

    def test_how_a_case_may_say_that_it_is_gone(self):
        names, rule = X._Names([self.PAGE]), self.RULES[2]["rule"]
        for said in ('"Note saved" is not visible', '"Note saved" is no longer shown', '"Note saved" disappears', "\"Note saved\" isn't displayed",
                     '"Note saved" is hidden', '"Note saved" is replaced with "How can we help?"', '"How can we help?" is shown instead of "Note saved"',
                     'رسالة "Note saved" لا تظهر', 'اختفاء رسالة "Note saved"', 'رسالة "Note saved" غير ظاهرة'):
            self.assertEqual(names.missing(rule, [case("C", (self.OPENED, ""), (self.HELP, '"How can we help?" is shown'), ("Look", said))]), None, said)
        for said in ('"Note saved" is shown', '"How can we help?" is not visible', 'The page shows "Note saved" and "How can we help?"'):
            self.assertEqual(names.missing(rule, [case("C", (self.ADD, '"Note saved" is shown'), (self.HELP, '"How can we help?" is shown'), ("Look", said))]),
                             ("gone", ['"Note saved"']), said)

    def test_two_cases_may_check_a_rule_together(self):
        rest = dict(case("Help asks after a note", (self.OPENED, ""), (self.ADD, ""), (self.HELP, '"How can we help?" is shown')), rule=3)
        out = self.write({"cases": [self.BUTTON, self.ANSWER, self.HALF, dict(rest, rule=3)]})
        self.assertEqual((self.left(out), len(out["cases"])), ([], 4))

    def test_a_half_case_of_the_saved_file_is_replaced(self):
        """In its place, so that the cases after it keep their id and script."""
        with tempfile.TemporaryDirectory() as d:
            path = X.save(d, self.write({"cases": [self.HALF, self.BUTTON, self.ANSWER]})["cases"])
            out = self.write({"cases": [self.WHOLE]}, saved=X.cases_of(path))
            self.assertEqual((self.left(out), out["in_file"], len(out["cases"])), ([], 2, 1))
            after = X.cases_of(X.add_to(path, out["cases"]))
            self.assertEqual(os.listdir(d), [os.path.basename(path)])
        self.assertEqual([(c["id"], c["title"]) for c in after], [("SITE-1", self.HALF["title"]), ("SITE-2", "Help is there"), ("SITE-3", "Help answers")])
        self.assertEqual([s["expected"] for s in after[0]["steps"]], [s["expected"] for s in self.WHOLE["steps"]])

    def test_locators_added_to_the_file_by_hand_stay(self):
        with tempfile.TemporaryDirectory() as d:
            path = X.save(d, self.write({"cases": [self.ANSWER]})["cases"])
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            for extra, fine in (("Preferred Locator", True), ("Owner", False)):         # nothing of a file may get lost
                with open(path, "w", encoding="utf-8-sig", newline="") as f:
                    csv.writer(f).writerows([rows[0] + [extra], rows[1] + [""], rows[2] + ["#help"]])
                self.assertEqual(X.can_add(path), fine)
                if fine:
                    steps = X.cases_of(X.add_to(path, self.write({"cases": [self.BUTTON]})["cases"]))[0]["steps"]
                    self.assertEqual([s.get("preferred_locator") for s in steps], [None, "#help"])
            self.assertFalse(X.can_add("") or X.can_add(path[:-3] + "xlsx"))


if __name__ == "__main__":
    unittest.main()
