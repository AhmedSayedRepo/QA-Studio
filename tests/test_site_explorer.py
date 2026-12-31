"""Site exploration: which links are followed, what is read, and which of the
AI's cases are kept. No browser and no AI here: a fake driver and a fake answer."""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import automation_file_source as F  # noqa: E402
import site_explorer as X  # noqa: E402

S = "https://shop.test"


def link(path, text="", nav=False, download=False):
    return {"href": path if ":" in path else S + path, "text": text, "nav": nav, "download": download}


def control(tag="input", name="", form=-1, **kw):
    # As the page reader gives it: a button's aname is often the text NEXT to it.
    button = tag == "button"
    return dict({"tag": tag, "type": "", "role": "", "aname": "Text next to it" if button else name, "text": name if button else "", "label": "", "aria": "", "placeholder": "", "name": "",
                 "options": [], "required": False, "visible": True, "form": form, "css": "x"}, **kw)


SITE = {
    "/": {"title": "Shop", "headings": ["Welcome"], "status": 200, "elements": [control("button", "Help")],
          "links": [link("/orders", "Orders", True), link("/logout", "Log out", True), link("/orders/1/delete", "x"),
                    link("https://other.test/", "Partner"), link("/price.pdf", "Prices"), link("/p/1", "Pen"),
                    link("/p/2", "Book"), link("/p/3", "Lamp"), link("/gone", "Old page"), link("/#top", "Top"),
                    link("mailto:a@b.com", "Mail"), link("/cart?add-to-cart=5", "Add"), link("/export", "Get", download=True)]},
    "/orders": {"title": "Orders", "headings": ["Your orders"], "status": 200,
                "links": [link("/", "Home", True), link("/contact", "Contact a@b.com")], "elements": []},
    "/contact": {"title": "Contact", "headings": ["Contact us"], "status": 200, "links": [],
                 "elements": [control(name="Email", form=0, type="email", required=True),
                              control("select", "Topic", form=0, options=["Sales", "Support"]),
                              control("button", "Send", form=0)]},
    "/p/1": {"title": "Pen", "headings": ["Pen"], "status": 200, "links": [], "elements": []},
    "/p/2": {"title": "Book", "headings": ["Book"], "status": 200, "links": [], "elements": []},
    "/gone": {"title": "Not found", "headings": [], "status": 404, "links": [], "elements": []},
}


class Driver:
    def __init__(self, site=SITE):
        self.site, self.opened, self.current_url = site, [], ""

    def get(self, url):
        self.opened.append(url[len(S):] or "/")
        self.current_url = url


def read(driver):
    return json.loads(json.dumps(driver.site[driver.current_url[len(S):] or "/"]))


def walk(limit=25, **kw):
    driver = Driver()
    return driver, X._walk(driver, S + "/", limit, read=read, wait=lambda s: None, **kw)


class Crawl(unittest.TestCase):
    def test_it_follows_only_safe_links_of_the_same_site(self):
        driver, out = walk()
        self.assertEqual(sorted(driver.opened), sorted(["/", "/orders", "/contact", "/p/1", "/p/2", "/gone"]))
        self.assertEqual([p["url"] for p in out["pages"]][:2], [S + "/", S + "/orders"])       # menus first

    def test_broken_pages_are_reported_not_used(self):
        _, out = walk()
        self.assertEqual(out["broken"], [{"url": S + "/gone", "status": 404, "from": S + "/"}])
        self.assertNotIn(S + "/gone", [p["url"] for p in out["pages"]])

    def test_the_limit_and_stop(self):
        self.assertEqual(len(walk(2)[1]["pages"]), 2)
        self.assertEqual(walk(should_stop=lambda: True)[1]["pages"], [])

    def test_the_time_limit(self):
        clock = iter(range(0, 10 ** 6, 400))
        _, out = walk(clock=lambda: next(clock))
        self.assertTrue(out["timed_out"])

    def test_a_page_that_leaves_the_site_is_not_read(self):
        class Away(Driver):
            def get(self, url):
                super().get(url)
                if url.endswith("/orders"):
                    self.current_url = "https://other.test/orders"
        driver = Away()
        out = X._walk(driver, S + "/", 25, read=read, wait=lambda s: None)
        self.assertNotIn("other.test", json.dumps(out["pages"]))

    def test_unsafe_links_in_other_languages(self):
        for path, text in (("/x", "تسجيل الخروج"), ("/x", "حذف"), ("/x", "Déconnexion"), ("/x", "Löschen"), ("/x", "Çıkış"),
                           ("/users/5/remove", ""), ("/a?action=approve", ""), ("/x", "Sign out")):
            self.assertFalse(X.safe_link(link(path, text), {"shop.test"}), (path, text))
        for path, text in (("/orders", "Orders"), ("/removable-discs", "Removable discs"), ("/silver", "Silver"), ("/x", "الطلبات")):
            self.assertTrue(X.safe_link(link(path, text), {"shop.test"}), (path, text))

    def test_a_link_with_personal_data_or_a_session_in_its_address_is_not_opened(self):
        for path in ("/u/a@b.com", "/x?session=abc", "/x?code=1", "/x?email=a"):
            self.assertFalse(X.safe_link(link(path, "Page"), {"shop.test"}), path)

    def test_the_names_of_links_it_would_not_open_are_not_kept(self):
        """A case that clicks "Delete" would delete something on every run."""
        page = X._page(S + "/orders", {"title": "", "headings": [], "links": [
            link("/orders/1", "Details"), link("/orders/1/delete", "Bin"), link("/logout", "Log out", True), link("/orders#", "Run now")],
            "elements": [control("button", "Delete order"), control("button", "Refresh")]}, {"shop.test"})
        self.assertEqual((page["links"], page["menu"], page["buttons"]), (["Details"], [], ["Refresh"]))

    def test_the_signed_in_user_is_not_kept(self):
        page = X._page(S + "/", {"title": "Hello Demo.User", "headings": [], "links": [], "elements": []}, {"shop.test"}, "demo.user")
        self.assertEqual(page["title"], "Hello [user]")

    def test_controls_are_named_by_their_own_text_not_their_neighbour(self):
        raw = {"title": "Notes", "headings": [], "links": [], "elements": [
            control("button", "Add note", aname="Help"), control("button", "Help", aname=""), control("button", "×", aname="Help", label="Close"),
            control("button", "", aname="Help"), control("button", "OK", label="Delete note"), control(aname="Add note", placeholder="Your note"), control(aname="Beside", label="Email"),
            control(aname="I agree", type="checkbox")]}
        page = X._page(S + "/", raw, {"shop.test"})
        self.assertEqual(page["buttons"], ["Add note", "Help", "Close"])
        self.assertEqual([f["label"] for f in page["forms"][0]["fields"]], ["Your note", "Email", "I agree"])

    def test_a_page_keeps_names_not_values_or_personal_data(self):
        _, out = walk()
        contact = next(p for p in out["pages"] if p["url"].endswith("/contact"))
        self.assertEqual(contact["forms"], [{"fields": [{"label": "Email", "type": "email", "required": True},
                                                        {"label": "Topic", "type": "select", "options": ["Sales", "Support"]}],
                                             "buttons": ["Send"]}])
        self.assertNotIn("a@b.com", json.dumps(out["pages"]))


def case(title, *steps):
    return {"title": title, "steps": [{"action": a, "expected": e} for a, e in steps]}


HOME = ("Open %s/" % S, '"Welcome" is shown')


class Cases(unittest.TestCase):
    def setUp(self):
        self.pages = walk()[1]["pages"]
        self.prompts = []

    def write(self, *cases, existing=(), forms=False):
        def ask(prompt):
            self.prompts.append(prompt)
            return json.dumps({"cases": list(cases)}) if len(self.prompts) == 1 else '{"cases": []}'
        return X.write_cases(self.pages, ask, existing=existing, forms=forms)

    def test_a_case_that_uses_real_names_is_kept(self):
        out = self.write(case("Orders open from the menu", HOME, ('Click the "Orders" link', '"Your orders" is shown')))
        self.assertEqual([c["title"] for c in out["cases"]], ["Orders open from the menu"])
        self.assertFalse(out["cases"][0]["check"])

    def test_a_control_or_page_that_is_not_on_the_site_drops_the_case(self):
        out = self.write(case("Made up", HOME, ('Click the "Invoices" link', "")),
                         case("Elsewhere", ("Open https://evil.test/", "")),
                         case("No page first", ('Click the "Orders" link', "")))
        self.assertEqual((out["cases"], out["dropped"]), ([], 3))

    def test_without_permission_no_case_touches_a_form_or_button(self):
        contact = ("Open %s/contact" % S, '"Contact us" is shown')
        bad = [case("Send", contact, ('Enter "a" in the "Email" field', "")), case("Press", contact, ('Click the "Send" button', "")),
               case("Pick", contact, ('Select "Sales" from the "Topic" dropdown', ""))]
        self.assertEqual(self.write(*bad)["cases"], [])
        self.prompts.clear()
        self.assertEqual(len(self.write(*bad, forms=True)["cases"]), 3)

    def test_an_expected_text_nobody_saw_is_marked_for_checking(self):
        out = self.write(case("Send", ("Open %s/contact" % S, ""), ('Click the "Send" button', '"Thank you" is shown')), forms=True)
        self.assertTrue(out["cases"][0]["check"])

    def test_what_exists_is_not_written_twice(self):
        one = case("Orders open from the menu", HOME, ('Click the "Orders" link', '"Your orders" is shown'))
        out = self.write(one, dict(one, title="Another name, same steps"), existing=["The Orders open from the menu"])
        self.assertEqual((out["cases"], out["repeated"]), ([dict(X._clean_case(one), title="Another name, same steps", check=False)], 1))
        self.assertIn("The Orders open from the menu", self.prompts[0])

    def test_the_same_steps_with_another_expected_result_are_two_cases(self):
        out = self.write(case("Orders open", HOME, ('Click the "Orders" link', '"Your orders" is shown')),
                         case("Address of the list", HOME, ('Click the "Orders" link', 'The URL contains "/orders"')),
                         case("Again in other words", HOME, ('Click the "Orders" link', 'the url contains "/orders"')))
        self.assertEqual((len(out["cases"]), out["repeated"]), (2, 1))

    def test_titles_that_differ_in_one_word_are_two_cases(self):
        out = self.write(case("Sending the contact form with an empty Email field shows an error", HOME),
                         case("Sending the contact form with an empty Topic field shows an error", HOME, ('Click the "Orders" link', "")))
        self.assertEqual(len(out["cases"]), 2)

    def test_a_broken_answer_is_not_a_crash(self):
        for reply in ("sorry", "[]", '{"cases": [1, {"title": 5}, {"title": "x", "steps": "y"}]}'):
            self.assertEqual(X.write_cases(self.pages, lambda p: reply)["cases"], [])

    def test_cases_written_before_the_ai_failed_are_kept(self):
        replies = iter([json.dumps({"cases": [case("Home", HOME)]})])

        def ask(prompt):
            try:
                return next(replies)
            except StopIteration:
                raise RuntimeError("out of credit") from None
        out = X.write_cases(self.pages * 3, ask)
        self.assertEqual((len(out["cases"]), out["error"]), (1, "out of credit"))
        with self.assertRaises(RuntimeError):
            X.write_cases(self.pages, ask)

    def test_the_file_opens_as_a_test_case_file(self):
        out = self.write(case("=Orders, open", HOME, ('Click the "Orders" link', '"Your orders" is shown')))
        with tempfile.TemporaryDirectory() as d:
            path = X.save(d, out["cases"])
            loaded = F.load_test_cases(path)
            self.assertEqual([c["title"] for c in X.cases_of(path)], ["Orders, open"])
            self.assertNotEqual(X.save(d, out["cases"]), path)          # never over an older file
        self.assertEqual((loaded[0]["title"], len(loaded[0]["steps"])), ("Orders, open", 2))
        self.assertEqual(loaded[0]["steps"][1]["action"], 'Click the "Orders" link')


class Tracker(unittest.TestCase):
    def setUp(self):
        import engine as E
        self.log = log = []

        def create(project, plan, suite, title, story):
            if title == "Refused":
                raise RuntimeError("no permission")
            log.append(("case", project, plan, suite, title, story))
            return "TC-%d" % len(log)
        self.ops = E._TrackerOps(
            connect=lambda p: None, discover_suites=lambda p, plan, ids: {ids[0]: "s1"} if ids[0] != "GONE" else {},
            fetch_stories=None, dedupe_suite=None, existing_titles=lambda p, plan, s: [{"title": "Already there"}],
            create_case=create, cases_for_suite=None, case_title=None, case_detail=None,
            write_steps=lambda i, xml, project=None, story_id=None: log.append(("steps", i, [s["action"] for s in E.parse_steps_xml(xml)])))

    def test_new_cases_go_under_the_story_with_their_steps(self):
        out = X.save_to_tracker(self.ops, "Shop", 7, "ST-1", [case("Orders <open>", HOME), case("already there", HOME), case("Refused", HOME)])
        self.assertEqual(out, {"created": ["TC-1"], "existed": 1, "failed": [("Refused", "no permission")]})
        self.assertEqual(self.log, [("case", "Shop", 7, "s1", "Orders <open>", "ST-1"), ("steps", "TC-1", [HOME[0]])])

    def test_without_a_place_for_the_story_nothing_is_written(self):
        with self.assertRaises(X.CannotExplore):
            X.save_to_tracker(self.ops, "Shop", 7, "GONE", [case("A", HOME)])
        self.assertEqual(self.log, [])


if __name__ == "__main__":
    unittest.main()
