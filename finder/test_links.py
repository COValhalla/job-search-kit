"""Tests for the posting link check before a job is shown.

Intent: a posting whose page answers "not found" is not shown (PostHog, Product Engineer, on a test digest:
"the page isn't found, the system needs to be updated to catch those"). Ashby's API still listed that job while its
page answered 404, so the finder opens each link it is about to show and leaves out a job whose page
is gone. A site that gives no clear answer keeps the job, marked, so a live job is never lost to a
refused check.

Fixtures are real: the postings are saved API responses, and finder/fixtures/link_answers.json holds
what each link answered when opened on 2026-11-01.

Run: python3 finder/test_links.py
"""

import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
from test_support import fixture, real_postings, sandbox  # noqa: E402

PAT_SETTINGS = F.load_json(os.path.join(F.PEOPLE_DIR, "pat", "settings.json"))
ANSWERS = {url: tuple(a) for url, a in fixture("link_answers").items() if not url.startswith("_")}
POSTHOG = F.parse_ashby(fixture("ashby_posthog"), {"slug": "posthog", "name": "PostHog"})[0]
POSTINGS = {j["key"]: j for j in real_postings() + [POSTHOG] + F.parse_adzuna(fixture("adzuna_us_python"))}


class RecordedLinks:
    """Stands in for finder.open_link with the answers each link gave on 2026-11-01, and records
    which links were opened. A link with no recorded answer fails the test rather than reach the
    network."""

    def __init__(self, answers=ANSWERS):
        self.answers, self.opened = answers, []

    def __call__(self, url, timeout=20):
        self.opened.append(url)
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer


def job_at(url, key="example:1"):
    return F.make_job(key.rsplit(":", 1)[0], "Example", key.rsplit(":", 1)[1], "Engineer", url, "", "", "", "")


class CheckLink(unittest.TestCase):
    def check(self, job, answers=ANSWERS):
        with mock.patch.object(F, "open_link", RecordedLinks(answers)) as opener:
            return F.check_link(job), opener.opened

    def test_the_posthog_job_ashby_still_listed_is_gone(self):
        self.assertTrue(fixture("ashby_posthog")["jobs"][0]["isListed"])  # the API says it is open
        (state, why), _ = self.check(POSTHOG)
        self.assertEqual(state, "gone")
        self.assertEqual(why, "the page answered 404, not found")

    def test_a_live_ashby_page_opens(self):
        (state, why), _ = self.check(POSTINGS["ashby:linear:0c7c2e26-0a98-42cf-a47c-9a3999fb513b"])
        self.assertEqual((state, why), ("open", ""))

    def test_a_closed_lever_page_is_gone(self):
        (state, _), _ = self.check(job_at("https://jobs.lever.co/ro/00000000-0000-0000-0000-000000000000",
                                          "lever:ro:00000000-0000-0000-0000-000000000000"))
        self.assertEqual(state, "gone")

    def test_a_greenhouse_link_sent_to_the_careers_page_is_gone(self):
        # Greenhouse answers a closed job with a redirect to the company's careers page, not a 404.
        (state, why), _ = self.check(job_at("https://job-boards.greenhouse.io/figma/jobs/1", "greenhouse:figma:1"))
        self.assertEqual(state, "gone")
        self.assertEqual(why, "the link now opens www.figma.com/careers/ instead of the posting")

    def test_a_greenhouse_link_moved_to_its_new_address_still_opens(self):
        job = job_at("https://boards.greenhouse.io/figma/jobs/5426468004?gh_jid=5426468004",
                     "greenhouse:figma:5426468004")
        (state, _), _ = self.check(job)
        self.assertEqual(state, "open")

    def test_a_site_that_refuses_the_check_keeps_the_job_with_a_reason(self):
        (state, why), _ = self.check(POSTINGS["adzuna:4801112233"])
        self.assertEqual((state, why), ("unknown", "the site answered 403"))

    def test_a_site_that_does_not_answer_keeps_the_job_with_a_reason(self):
        url = POSTINGS["hn:49924016"]["url"]
        (state, why), _ = self.check(POSTINGS["hn:49924016"], {url: urllib.error.URLError("timed out")})
        self.assertEqual((state, why), ("unknown", "the site did not answer (URLError)"))

    def test_a_linkedin_job_page_is_never_opened(self):
        # alerts.py promises a LinkedIn job page is only linked, never requested.
        (state, _), opened = self.check(job_at("https://www.linkedin.com/jobs/view/4312345678/",
                                               "linkedin-alert:4312345678"))
        self.assertEqual(state, "unchecked")
        self.assertEqual(opened, [])


class DigestRun(unittest.TestCase):
    """A finder run for Pat with the scorer faked: the best-ranked job's page is gone."""

    SCORES = {"ashby:posthog:20ab9628-20ff-4ae3-bd6a-46ae7e9dc6b8": 5,
              "ashby:linear:0c7c2e26-0a98-42cf-a47c-9a3999fb513b": 4,
              "hn:49924016": 4, "adzuna:4801112233": 4, "hn:49925526": 3}

    def fake_score(self, profile, verdicts, batch, settings):
        return {j["key"]: {"key": j["key"], "score": self.SCORES[j["key"]], "reason": "Fits.", "gaps": "none",
                           "product_direction": False, "employees": None, "inside_boundary": "not_applicable",
                           "mission": False} for j in batch}, {}, 0.0

    def run_finder(self, tmp, opener):
        path = os.path.join(tmp, "settings.json")
        F.save_json(path, dict(PAT_SETTINGS, digest_top_n=3))
        jobs = [POSTINGS[k] for k in self.SCORES]
        with sandbox(tmp), mock.patch.object(F, "SETTINGS_PATH", path), \
                mock.patch.object(F, "open_link", opener), \
                mock.patch.object(F, "fetch_all", return_value=(jobs, [])), \
                mock.patch.object(F, "build_profile", return_value="PROFILE"), \
                mock.patch.object(F, "score_batch", side_effect=self.fake_score):
            result = F.run("2026-11-02")
            return result, F.load_seen()

    def test_a_gone_job_is_left_out_named_and_its_place_filled(self):
        opener = RecordedLinks()
        with tempfile.TemporaryDirectory() as tmp:
            result, seen = self.run_finder(tmp, opener)
        text = result["text"]
        self.assertNotIn(POSTHOG["url"], text)
        self.assertIn("Left out because the posting page no longer opens: PostHog, Product Engineer "
                      "(the page answered 404, not found).", text)
        # The next three by rank fill the digest, numbered from 1, so a reply's numbers match.
        self.assertEqual([(r["n"], r["key"]) for r in result["shown"]],
                         [(1, "ashby:linear:0c7c2e26-0a98-42cf-a47c-9a3999fb513b"), (2, "hn:49924016"),
                          (3, "adzuna:4801112233")])
        self.assertIn("1. **Product Engineer**, Linear", text)
        self.assertEqual(seen["jobs"][POSTHOG["key"]]["decision"], "link gone: the page answered 404, not found")
        # Only the links it takes to fill the digest are opened: the fifth job's page is not.
        self.assertNotIn(POSTINGS["hn:49925526"]["url"], opener.opened)

    def test_a_link_that_could_not_be_checked_is_shown_with_a_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, _ = self.run_finder(tmp, RecordedLinks())
        self.assertIn("   - Link: https://www.adzuna.com/details/4801112233 (the finder could not check that it "
                      "opens: the site answered 403)", result["text"])
        self.assertIn(f"   - Link: {POSTINGS['hn:49924016']['url']}\n", result["text"])

    def test_when_every_good_job_is_gone_the_digest_says_so(self):
        gone = {url: (404, url) for url in ANSWERS}
        with tempfile.TemporaryDirectory() as tmp:
            result, _ = self.run_finder(tmp, RecordedLinks(gone))
        self.assertEqual(result["shown"], [])
        self.assertIn("No new job scored 3 or higher with a link that still opens.", result["text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
