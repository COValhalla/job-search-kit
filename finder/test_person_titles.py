"""Tests for one person's own title patterns: a person's settings can add job titles to the shared
search, and the level and role exclusions still apply to them.

Intent: each person in people/ sets their own rules.title_patterns (settings.json), so the search
follows their target roles rather than the shared defaults. Sam Example, a made-up person, adds
"Solutions Engineer" to Pat's titles; these tests check the added title passes for Sam only, and
that senior-level and unrelated roles are still dropped for both.

Run: python3 finder/test_person_titles.py
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
from test_support import SAMPLE_PERSON, SECOND_PERSON, fixture  # noqa: E402

ADDED_TITLE = "Solutions Engineer"


def find(jobs, title):
    matches = [j for j in jobs if j["title"] == title]
    if len(matches) != 1:
        raise AssertionError(f"expected one fixture job titled {title!r}, found {len(matches)}")
    return matches[0]


class PersonalTitles(unittest.TestCase):
    """Each person's real rules, read from their folder, applied to a remote US posting so that only
    the title and level rules can drop it."""

    @classmethod
    def setUpClass(cls):
        cls.sam_rules = F.load_json(os.path.join(F.PEOPLE_DIR, SECOND_PERSON, "settings.json"))["rules"]
        cls.pat_rules = F.load_json(os.path.join(F.PEOPLE_DIR, SAMPLE_PERSON, "settings.json"))["rules"]
        linear = F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})
        cls.base = dict(find(linear, "Product Engineer"), location="Remote, United States", workplace="")

    def check(self, rules, title):
        return F.check_rules(dict(self.base, title=title), rules)

    def test_a_title_the_person_adds_passes_for_that_person(self):
        ok, reason, _, _, _ = self.check(self.sam_rules, ADDED_TITLE)
        self.assertTrue(ok, f"dropped: {reason}")

    def test_the_same_title_is_dropped_for_a_person_who_did_not_add_it(self):
        ok, reason, _, _, _ = self.check(self.pat_rules, ADDED_TITLE)
        self.assertFalse(ok)
        self.assertEqual(reason, "title not a target role")

    def test_senior_level_of_an_added_title_still_passes(self):
        ok, reason, _, _, _ = self.check(self.sam_rules, "Senior Solutions Engineer")
        self.assertTrue(ok, f"dropped: {reason}")

    def test_a_level_excluded_role_stays_dropped_for_everyone(self):
        # "Staff" is in each person's level_exclude; each title also matches that person's own patterns,
        # so only the level rule can drop it.
        for name, rules, title in ((SECOND_PERSON, self.sam_rules, "Staff Solutions Engineer"),
                                   (SAMPLE_PERSON, self.pat_rules, "Staff Software Engineer")):
            with self.subTest(person=name):
                ok, reason, _, _, _ = self.check(rules, title)
                self.assertFalse(ok)
                self.assertEqual(reason, f"level outside {rules['level_label']}")

    def test_unrelated_roles_stay_dropped_for_everyone(self):
        for rules in (self.sam_rules, self.pat_rules):
            with self.subTest(rules=rules is self.sam_rules and "sam" or "pat"):
                ok, reason, _, _, _ = self.check(rules, "Registered Nurse")
                self.assertFalse(ok)
                self.assertEqual(reason, "title not a target role")


if __name__ == "__main__":
    unittest.main()
