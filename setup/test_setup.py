"""Tests for the setup steps: the public health preset and setup/check_person.py, and the finder's
handling of an empty stack list that the preset uses.

Intent: setup must not hand the morning run a
half-filled folder, so the check names every blank setting; and the preset's empty stack lists must
not change the finder's output. Postings are the saved real API responses in finder/fixtures.

Run: python3 setup/test_setup.py
"""

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "finder"))

import check_person as C  # noqa: E402
import finder as F  # noqa: E402
from test_support import real_postings  # noqa: E402

PRESET = os.path.join(ROOT, "setup", "presets", "public-health.settings.json")


def preset():
    with open(PRESET, encoding="utf-8") as f:
        return json.load(f)


def filled_preset():
    """The preset with made-up, clearly fictional answers, as setup would write them."""
    settings = preset()
    settings["name"] = "Sample Person"
    settings["mail"]["digest_to"] = "sample.person@example.com"
    settings["rules"]["pay_floor"] = 90000
    settings["rules"]["home_state"] = {"name": "Georgia", "abbr": "GA"}
    settings["rules"]["commute_in_area"] = ["Decatur"]
    return settings


class BlankPreset(unittest.TestCase):
    """A folder whose settings still hold the preset's blanks is refused, naming each blank."""

    def test_blank_preset_names_each_missing_answer(self):
        todo = C.settings_problems(preset())
        text = " ".join(todo)
        for key in ("settings: name", "mail.digest_to", "rules.pay_floor", "rules.home_state"):
            self.assertIn(key, text, f"the check should name {key} as still blank")
        self.assertNotIn("rules.title_patterns", text, "the preset's titles are filled in and count as set")
        self.assertNotIn("sources.boards", text, "the preset's source choices are valid")

    def test_empty_commute_and_stack_lists_are_allowed(self):
        settings = filled_preset()
        settings["rules"]["commute_in_area"] = []
        settings["rules"]["commute_out_of_area"] = []
        settings["rules"]["commute_address_check"] = []
        settings["stack"]["prefer"] = []
        settings["stack"]["against"] = []
        self.assertEqual(C.settings_problems(settings), [])

    def test_a_filled_preset_is_all_set(self):
        self.assertEqual(C.settings_problems(filled_preset()), [])

    def test_a_city_check_needs_both_sides_of_the_boundary(self):
        settings = filled_preset()
        settings["rules"]["commute_address_check"] = ["Atlanta"]
        self.assertTrue(any("commute boundary" in p for p in C.settings_problems(settings)))
        settings["rules"]["commute_boundary"] = {"inside": "north of the river", "outside": "south of the river"}
        self.assertEqual(C.settings_problems(settings), [])

    def test_a_malformed_address_is_refused(self):
        settings = filled_preset()
        settings["mail"]["digest_to"] = "not an address"
        self.assertTrue(any("mail.digest_to" in p for p in C.settings_problems(settings)))


class DigestMode(unittest.TestCase):
    """Intent: a digest is sent by email or read in the app, and only an email digest needs an address."""

    def test_an_app_digest_needs_no_email_address(self):
        settings = filled_preset()
        settings["digest_by"] = "app"
        settings["mail"]["digest_to"] = ""
        self.assertEqual(C.settings_problems(settings), [])

    def test_an_email_digest_without_an_address_is_named(self):
        settings = filled_preset()
        settings["digest_by"] = "email"
        settings["mail"]["digest_to"] = ""
        self.assertTrue(any("mail.digest_to" in p for p in C.settings_problems(settings)))

    def test_an_unknown_way_of_getting_the_digest_is_named(self):
        settings = filled_preset()
        settings["digest_by"] = "sms"
        self.assertTrue(any("how the digest arrives" in p for p in C.settings_problems(settings)))


class FolderCheck(unittest.TestCase):
    """problems() on a made-up person's folder, step by step."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.person = os.path.join(self.tmp, "sample")
        os.makedirs(os.path.join(self.person, "context"))
        os.makedirs(os.path.join(self.person, "timeline"))
        for name in ("SETUP.md", "rules.md"):
            shutil.copy(os.path.join(ROOT, "setup", "starter", name), self.person)
        with open(os.path.join(self.person, "context", "career_context.md"), "w", encoding="utf-8") as f:
            f.write("# Sample\n")
        with open(os.path.join(self.person, "timeline", "example_role_2020.yaml"), "w", encoding="utf-8") as f:
            f.write("role: Example\n")
        shutil.copy(os.path.join(ROOT, "setup", "starter", "cv.yaml"), self.person)

    def test_starter_cv_is_refused_until_replaced(self):
        todo = C.problems(self.person)
        self.assertTrue(any("placeholder text" in p for p in todo))

    def test_a_person_with_no_settings_is_not_yet_a_person(self):
        # The morning run reads a folder only when settings.json exists, so a folder with no
        # settings yet must be reported as not set up.
        self.assertTrue(any("settings.json" in p for p in C.problems(self.person)))


class StackFix(unittest.TestCase):
    """An empty stack list finds nothing, so the digest line reads "none" and no posting is marked
    Node.js/TypeScript because of an empty list. Uses real saved postings."""

    def test_empty_stack_lists_find_no_terms_on_real_postings(self):
        empty = {"prefer": [], "against": [], "against_penalty": 0}
        for job in real_postings()[:6]:
            scan = F.stack_scan(job, empty)
            self.assertIn("Preferred stack terms: none. Node.js/TypeScript terms: none.", scan["line"],
                          job["title"])
            self.assertFalse(scan["main_against"], job["title"])

    def test_phrase_re_empty_matches_nothing(self):
        self.assertIsNone(F.phrase_re([]).search("python node.js typescript fastapi"))


if __name__ == "__main__":
    unittest.main()
