"""Tests for the person folders in people/ (finder.py use_person and only_person).

Intent: each person's search settings live in their own folder and the finder reads them from there, so
"a second person with another home state and titles gets different rule results". Postings are the saved
real API responses; the sample person's settings are the made-up ones in fixtures/sample_person.

Run: python3 finder/test_people.py
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
from test_support import fixture, real_postings  # noqa: E402

PERSON_GLOBALS = ("PEOPLE_DIR", "PERSON", "PERSON_DIR", "SETTINGS_PATH", "WATCH_PATH",
                  "SEEN_PATH", "VERDICTS_PATH", "OUT_DIR")


def keep_person():
    """Restores the finder's person paths after a test that switches person."""
    return mock.patch.multiple(F, **{name: getattr(F, name) for name in PERSON_GLOBALS})


def find(jobs, title):
    matches = [j for j in jobs if j["title"] == title]
    if len(matches) != 1:
        raise AssertionError(f"expected one fixture job titled {title!r}, found {len(matches)}")
    return matches[0]


class SecondPerson(unittest.TestCase):
    """A second folder in people/ with another home state, titles and scorer target. The first
    person's settings.json is copied unchanged from the project."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        first = "pat"  # the first person's real settings, read directly: no person is picked at import
        pat_settings = os.path.join(F.PEOPLE_DIR, first, "settings.json")
        with open(pat_settings, encoding="utf-8") as f:
            settings = json.load(f)
        os.makedirs(os.path.join(self.tmp, first))
        shutil.copy(pat_settings, os.path.join(self.tmp, first, "settings.json"))
        second = dict(settings, name="Sam Example",
                      scorer={"target": "Target: Manager roles in clinical and marketing operations."})
        second["rules"] = dict(settings["rules"], home_state={"name": "New York", "abbr": "NY"},
                               title_patterns=["managers?"], level_exclude=["director", "vp", "intern"],
                               level_label="below Director")
        os.makedirs(os.path.join(self.tmp, "sam"))
        with open(os.path.join(self.tmp, "sam", "settings.json"), "w", encoding="utf-8") as f:
            json.dump(second, f)
        self.first = first
        patcher = keep_person()
        patcher.start()
        self.addCleanup(patcher.stop)
        F.PEOPLE_DIR = self.tmp

    def results(self, person, job):
        F.use_person(person)
        rules = F.load_json(F.SETTINGS_PATH)["rules"]
        return F.check_rules(job, rules)[:3], F.place_verdict(job, rules)[:2]

    def test_each_person_gets_their_own_rule_results(self):
        jobs = real_postings()
        ro_claims = find(jobs, "Associate Manager, Clinical Claims")  # Ro: "New York, NY or Remote"
        linear_pm = find(F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"}),
                         "Product Manager")
        linear_pe = [j for j in jobs if j["title"] == "Product Engineer" and "North America" in j["location"]][0]

        self.assertEqual(F.people(), sorted([self.first, "sam"]))
        # Home state: a remote job limited to New York is Remote US only for the New York person.
        first_rules, first_place = self.results(self.first, ro_claims)
        pat_rules, pat_place = self.results("sam", ro_claims)
        self.assertEqual(first_place, (False, f"remote limited to states that exclude "
                                              f"{F.load_json(os.path.join(self.tmp, self.first, 'settings.json'))['rules']['home_state']['name']}"))
        self.assertEqual(pat_place, (True, ""))
        self.assertEqual(pat_rules, (True, "", ["Remote US"]))
        self.assertFalse(first_rules[0])
        # Titles: each person's own titles decide which of two real Linear postings pass.
        self.assertEqual(self.results(self.first, linear_pm)[0][:2], (False, "title not a target role"))
        self.assertEqual(self.results("sam", linear_pm)[0], (True, "", ["Remote US"]))
        self.assertEqual(self.results(self.first, linear_pe)[0], (True, "", ["Remote US"]))
        self.assertEqual(self.results("sam", linear_pe)[0][:2], (False, "title not a target role"))

    def test_the_scorer_reads_the_target_from_the_persons_folder(self):
        job = find(real_postings(), "Associate Manager, Clinical Claims")
        sent = []

        def fake_claude(prompt, timeout=1800):
            sent.append(prompt)
            return {"result": "[]", "usage": {}}

        with mock.patch.object(F, "claude_call", side_effect=fake_claude):
            for person in (self.first, "sam"):
                F.use_person(person)
                F.score_batch("PROFILE", "(none yet)", [job], F.load_json(F.SETTINGS_PATH))
        self.assertIn("Target: Manager roles in clinical and marketing operations.", sent[1])
        self.assertNotIn("Target: Manager roles", sent[0])
        self.assertIn(F.load_json(os.path.join(self.tmp, self.first, "settings.json"))["scorer"]["target"], sent[0])

    def test_two_people_and_no_name_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            F.only_person()
        self.assertIn("--person", str(caught.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
