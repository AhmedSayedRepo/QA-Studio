"""The page attached to the Sprint Summary email: everything in it, sections that fold."""
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine as E


def data(n=385, **more):
    states = ["Released", "In QA", "New"]
    stories = [{"id": f"DEMO-{i}", "title": f"Story number {i}.", "state": states[i % 3],
                "assigned_to": "Mona Demo", "test_cases": 1} for i in range(n)]
    by = {}
    for s in stories:
        by[s["state"]] = by.get(s["state"], 0) + 1
    return {"plan_name": "Demo / release: 7", "iteration": "Sprint 7", "total_stories": n, "total_test_cases": n,
            "by_state": by, "stories": stories, "project": "Demo", "org": "",
            "url_map": {s["id"]: f"https://x.test/browse/{s['id']}" for s in stories}, **more}


class Page(unittest.TestCase):
    def test_every_story_once_under_its_status(self):
        html = E.build_sprint_summary_page(data())
        for i in range(385):
            self.assertEqual(html.count(f"Story number {i}."), 1, i)
        self.assertNotIn("more, see", html)
        # Status breakdown and the three statuses, each in a section of its own.
        self.assertEqual(html.count("<details"), 4)
        self.assertEqual(html.count("<summary"), html.count("</details>"))

    def test_a_long_sprint_starts_folded_a_short_one_open(self):
        self.assertEqual(E.build_sprint_summary_page(data(385)).count("<details open"), 1)
        self.assertEqual(E.build_sprint_summary_page(data(6)).count("<details open"), 4)

    def test_one_file_without_script(self):
        html = E.build_sprint_summary_page(data(3))
        self.assertNotIn("cid:", html)
        self.assertIn("data:image/png;base64,", html)
        self.assertNotIn("<script", html)
        self.assertFalse(re.search(r"\son\w+=", html))

    def test_bugs_and_text_from_the_tracker(self):
        html = E.build_sprint_summary_page(data(1, bugs=[
            {"id": "B-1", "title": "<script>x</script>", "state": "Open", "url": "https://x.test/browse/B-1"}]))
        self.assertIn("&lt;script&gt;x", html)
        self.assertNotIn("<script", html)
        self.assertIn("https://x.test/browse/B-1", html)
        self.assertNotIn(">Bugs", E.build_sprint_summary_page(data(1, bugs=[])))

    def test_an_empty_sprint(self):
        self.assertIn("Demo / release: 7", E.build_sprint_summary_page(data(0)))


class Sending(unittest.TestCase):
    def send(self, d, **patches):
        seen = {}

        def report(to, subject, html, attachments=None):
            seen.update(to=to, subject=subject, html=html, names=[os.path.basename(p) for p in attachments],
                        pages=[open(p, encoding="utf-8").read() for p in attachments], paths=attachments)
            return True, ""
        with mock.patch.multiple(E, send_report=report, **patches):
            self.assertEqual(E.send_sprint_summary(["qa@x.test"], d), (True, ""))
        return seen

    def test_the_page_goes_with_the_email(self):
        seen = self.send(data())
        self.assertRegex(seen["names"][0], r"^Sprint_Summary_Demo_release_7_\d{4}-\d\d-\d\d\.html$")
        self.assertIn("Story number 384.", seen["pages"][0])
        self.assertIn("and 335 more, see the attached file", seen["html"])
        self.assertLess(len(seen["html"].encode()), 102 * 1024)     # Gmail cuts a longer one
        self.assertFalse(os.path.exists(seen["paths"][0]))      # nothing stays behind

    def test_an_arabic_name_stays_readable(self):
        self.assertIn("إصدار_تجريبي", self.send(data(1, plan_name="إصدار تجريبي"))["names"][0])

    def test_without_the_page_the_email_still_goes_and_does_not_mention_it(self):
        seen = self.send(data(), build_sprint_summary_page=mock.Mock(side_effect=OSError))
        self.assertEqual(seen["names"], [])
        self.assertNotIn("attached", seen["html"])


if __name__ == "__main__":
    unittest.main()
