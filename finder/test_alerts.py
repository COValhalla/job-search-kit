"""Tests for the employer board lookup, the alert reply skip and the alert reader (finder/alerts.py, mail.py,
picks.py, finder.py).

Intent: a new alert employer is looked up on the public Greenhouse,
Lever and Ashby job lists with at most three requests, stopping at the first board; it is checked once
and never asked again; a board found is followed; a failed request is not recorded as "no board".
A hand-forwarded alert sent to a +tag address is never read as a digest reply.

Intent: a LinkedIn job alert is read into one job per job block, with
the clean job link and the alert's sent date. Routing by +tag: an alert tagged +sam is read only in Sam's
run, and one tagged +pat only in Pat's, for Tech Jobs for Good and LinkedIn alike. Untagged mail goes to the
person whose digest address forwarded it by hand, otherwise to everyone who turned its kind on. Sam's own
alert jobs skip their title and level rules and keep the place rule. A saved copy of the alert, redacted, is
the fixture (finder/fixtures/linkedin_alert_forward.eml); the Care Access board is its saved real response.

The board APIs are stood in for by the real saved responses in finder/fixtures; every other address
answers 404, as the public APIs do for a slug with no board. The alerts inbox is a fake IMAP.

Run: python3 finder/test_alerts.py
"""

import email
import email.policy
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
import test_support  # noqa: E402,F401  (points the finder at the sample people, Pat and Sam)
import alerts as A  # noqa: E402
import mail  # noqa: E402
import daily  # noqa: E402
import picks as P  # noqa: E402
from test_support import FakeIMAP, fixture, raw_reply  # noqa: E402

ALERTS_INBOX = "sample.alerts@example.test"
SECRET = "abcdefghijklmnop"  # a stand-in app password, never printed
PROTON = "pat@example.test"
DIGEST_ADDRESS = "pat@example.test"  # the redacted digest address in the saved sample
SAMPLE = os.path.join(HERE, "fixtures", "tjfg_alert_forward.eml")  # a real hand-forwarded alert, addresses redacted


class FakeBoards:
    """Stands in for the public board APIs. answers maps a board address to the saved real response;
    failing lists addresses that answer 500. Every other address is a 404, like the real APIs."""

    def __init__(self, answers=None, failing=()):
        self.answers = answers or {}
        self.failing = set(failing)
        self.requested = []

    def __call__(self, url):
        self.requested.append(url)
        if url in self.failing:
            raise urllib.error.HTTPError(url, 500, "Server Error", None, None)
        if url in self.answers:
            return self.answers[url]
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)


class EmployerSlug(unittest.TestCase):
    def test_company_words_and_a_leading_the_are_dropped(self):
        self.assertEqual(A.employer_slug("Linear, Inc."), "linear")
        self.assertEqual(A.employer_slug("The Ro Company"), "ro")
        self.assertEqual(A.employer_slug("Bitwarden"), "bitwarden")
        self.assertEqual(A.employer_slug("  "), "")


class FindBoard(unittest.TestCase):
    def test_greenhouse_board_is_found_on_the_first_request(self):
        fake = FakeBoards({F.board_url("greenhouse", "bitwarden"): fixture("greenhouse_bitwarden")})
        board, status = A.find_board("Bitwarden, Inc.", fetch=fake)
        self.assertEqual(status, "found")
        self.assertEqual(board, {"kind": "greenhouse", "slug": "bitwarden", "name": "Bitwarden, Inc."})
        self.assertEqual(fake.requested, [F.board_url("greenhouse", "bitwarden")])

    def test_lever_board_is_found_on_the_second_request(self):
        fake = FakeBoards({F.board_url("lever", "ro"): fixture("lever_ro")})
        board, status = A.find_board("Ro", fetch=fake)
        self.assertEqual((status, board["kind"]), ("found", "lever"))
        self.assertEqual(len(fake.requested), 2)

    def test_ashby_board_is_found_on_the_third_request_and_no_more_are_asked(self):
        fake = FakeBoards({F.board_url("ashby", "linear"): fixture("ashby_linear")})
        board, status = A.find_board("Linear", fetch=fake)
        self.assertEqual((status, board["kind"]), ("found", "ashby"))
        self.assertEqual(len(fake.requested), 3)

    def test_no_board_on_any_platform_is_none_after_exactly_three_requests(self):
        fake = FakeBoards()
        board, status = A.find_board("Zzqx Notacompany, LLC", fetch=fake)
        self.assertEqual((board, status), (None, "none"))
        self.assertEqual(len(fake.requested), 3)
        self.assertEqual({u.split("//", 1)[1].split("/", 1)[0] for u in fake.requested},
                         {"boards-api.greenhouse.io", "api.lever.co", "api.ashbyhq.com"})

    def test_a_failed_request_is_unknown_so_the_employer_is_not_recorded_as_boardless(self):
        fake = FakeBoards(failing=[F.board_url("lever", "acme")])
        board, status = A.find_board("Acme", fetch=fake)
        self.assertEqual((board, status), (None, "unknown"))
        self.assertEqual(len(fake.requested), 3)

    def test_an_empty_name_asks_nothing(self):
        fake = FakeBoards()
        self.assertEqual(A.find_board("", fetch=fake), (None, "none"))
        self.assertEqual(fake.requested, [])


class RecordsAndFollowing(unittest.TestCase):
    def test_an_employer_is_checked_once_and_its_result_is_kept(self):
        state = {"employers": {}, "followed": []}
        self.assertTrue(A.needs_check(state, "Linear, Inc."))
        A.record_check(state, "Linear, Inc.", None, "2026-11-02")
        self.assertFalse(A.needs_check(state, "Linear"))
        self.assertEqual(state["employers"]["linear"], {"name": "Linear, Inc.", "checked": "2026-11-02", "board": None})

    def test_a_found_board_is_followed_once_and_merged_into_the_watch_list_once(self):
        state = {"employers": {}, "followed": []}
        linear = {"kind": "ashby", "slug": "linear", "name": "Linear"}
        self.assertTrue(A.follow(state, linear, "2026-11-02"))
        self.assertFalse(A.follow(state, linear, "2026-11-03"))
        watch = {"greenhouse": [{"slug": "bitwarden", "name": "Bitwarden"}]}
        merged = A.with_followed(watch, state)
        self.assertEqual(merged["ashby"], [{"slug": "linear", "name": "Linear"}])
        self.assertEqual(merged["greenhouse"], [{"slug": "bitwarden", "name": "Bitwarden"}])
        self.assertEqual(watch, {"greenhouse": [{"slug": "bitwarden", "name": "Bitwarden"}]})  # not changed

    def test_the_followed_list_survives_a_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state", "alerts.json")
            state = {"employers": {}, "followed": []}
            A.follow(state, {"kind": "lever", "slug": "ro", "name": "Ro"}, "2026-11-02")
            A.save_state(state, path)
            self.assertEqual(A.load_state(path)["followed"][0]["slug"], "ro")
            self.assertEqual(A.load_state(os.path.join(tmp, "missing.json")),
                             {"employers": {}, "followed": [], "seen_ids": []})


class PlusAddressReplies(unittest.TestCase):
    def test_the_plus_address_is_found_in_the_recipients_and_a_plain_address_is_not(self):
        self.assertEqual(mail.tagged_recipient(ALERTS_INBOX, [PROTON, "Pat <sample.alerts+pat@example.test>"]),
                         "sample.alerts+pat@example.test")
        self.assertIsNone(mail.tagged_recipient(ALERTS_INBOX, [ALERTS_INBOX]))
        self.assertIsNone(mail.tagged_recipient(ALERTS_INBOX, ["someone+x@example.org"]))

    def test_a_hand_forwarded_alert_is_skipped_and_the_cursor_moves_on(self):
        alert = raw_reply(PROTON, "sample.alerts+pat@example.test", "Fwd: Tech Jobs for Good alert",
                          "Software Engineer at Linear, Inc.", "<alert-12@example.test>")
        imap = FakeIMAP("imap.gmail.com", 993, search_uids=[12], raw={12: alert})
        box = mail.Mailbox(ALERTS_INBOX, SECRET, PROTON, imap_factory=lambda h, p, timeout=None: imap)
        state = {"picks": {}, "digests": {}, "replies": {"last_uid": 0}, "verdicts": []}
        lines = P.process_replies(box, state, "2026-11-02")
        self.assertEqual(lines, [])  # no "did not answer a digest" line
        self.assertEqual(state["replies"]["last_uid"], 12)

    def test_a_plain_reply_from_the_same_address_is_still_read_as_a_digest_reply(self):
        # Control: the same sender without a +tag reaches apply_reply, which says it answers no digest.
        reply = raw_reply(PROTON, ALERTS_INBOX, "Re: Job digest 2026-11-01", "1 yes", "<reply-13@example.test>",
                          in_reply_to="<digest-x@test.invalid>")
        imap = FakeIMAP("imap.gmail.com", 993, search_uids=[13], raw={13: reply})
        box = mail.Mailbox(ALERTS_INBOX, SECRET, PROTON, imap_factory=lambda h, p, timeout=None: imap)
        state = {"picks": {}, "digests": {}, "replies": {"last_uid": 0}, "verdicts": []}
        lines = P.process_replies(box, state, "2026-11-02")
        self.assertIn("did not answer a digest", lines[0])


def sample_raw():
    with open(SAMPLE, "rb") as f:
        return f.read()


def sample_text():
    return email.message_from_bytes(sample_raw(), policy=email.policy.default).get_body(
        preferencelist=("plain",)).get_content()


class FakeAlertBox:
    """What read_new_alerts needs from the mailbox: the real parser over the raw messages, leaving out
    those already done, as the real fetch does."""

    def __init__(self, raws):
        self.raws = raws

    def fetch_alerts(self, known_ids):
        out = []
        for uid, raw in sorted(self.raws.items()):
            item = mail.parse_reply(uid, raw, ALERTS_INBOX)
            if item["alert"] and item["message_id"] not in known_ids:
                out.append(item)
        return out


class SampleAlert(unittest.TestCase):
    def test_every_job_line_of_the_real_alert_is_read_as_one_job(self):
        expected = len(re.findall(r"^> - \u200b\[", sample_text(), re.M))  # counted from the email itself
        jobs = A.alert_jobs(sample_text(), "2026-10-29")
        self.assertEqual(len(jobs), expected)
        self.assertEqual(len({j["title"] for j in jobs}), expected)

    def test_the_fields_come_from_the_line_and_the_link_is_the_job_page(self):
        jobs = A.alert_jobs(sample_text(), "2026-10-29")
        water = next(j for j in jobs if j["company"] == "The Water Project")
        self.assertEqual((water["title"], water["location"], water["pay_hint"]),
                         ("Director of Technology", "Remote (US)", "$140K - $160K"))
        self.assertEqual((water["key"], water["url"]), ("tjfg-alert:37227", "https://techjobsforgood.com/jobs/37227/"))
        self.assertEqual(water["posted"], "2026-10-29")
        self.assertEqual(jobs[0]["title"], "Manager, Information Technology")  # the first line in the email
        for job in A.alert_jobs(sample_text(), "2026-10-29"):
            self.assertEqual(urllib.parse.urlsplit(job["url"]).hostname, "techjobsforgood.com")

    def test_the_hand_forward_is_alert_mail_and_an_ordinary_reply_is_not(self):
        self.assertTrue(mail.parse_reply(9, sample_raw(), ALERTS_INBOX)["alert"])
        plain = raw_reply(PROTON, ALERTS_INBOX, "Re: Job digest", "1 yes", "<reply-2@example.test>")
        self.assertFalse(mail.parse_reply(2, plain, ALERTS_INBOX)["alert"])

    def test_the_forward_from_the_digest_address_is_not_read_as_a_digest_answer(self):
        imap = FakeIMAP("imap.gmail.com", 993, search_uids=[9], raw={9: sample_raw()})
        box = mail.Mailbox(ALERTS_INBOX, SECRET, DIGEST_ADDRESS, imap_factory=lambda h, p, timeout=None: imap)
        state = {"picks": {}, "digests": {}, "replies": {"last_uid": 0}, "verdicts": []}
        self.assertEqual(P.process_replies(box, state, "2026-11-02"), [])
        self.assertEqual(state["replies"]["last_uid"], 9)


class ReadingAlerts(unittest.TestCase):
    def read(self, raws, path, fetch):
        return A.read_new_alerts(FakeAlertBox(raws), "2026-11-02", fetch=fetch, path=path)

    def test_each_employer_is_asked_at_most_three_times_and_not_again_once_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "alerts.json")
            fake = FakeBoards()
            result = self.read({9: sample_raw()}, path, fake)
            employers = len({j["company"] for j in result["jobs"]})
            self.assertEqual(len(fake.requested), 3 * employers)  # every platform, 404 each time
            A.finish_alerts(result)
            again = FakeBoards()
            self.read({9: sample_raw()}, path, again)  # the same mail, read a second time
            self.assertEqual(again.requested, [])  # employers checked; nothing is asked again

    def test_a_job_with_no_board_is_scored_from_the_alert_and_marked(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.read({9: sample_raw()}, os.path.join(tmp, "a.json"), FakeBoards())
            self.assertEqual(len(result["jobs"]), len(A.alert_jobs(sample_text())))
            self.assertTrue(all(j["alert_only"] == "no public board" for j in result["jobs"]))
            self.assertIn("Tech Jobs for Good alerts read this run: 1 email(s) with 12 job(s).", result["notes"])

    def test_a_found_board_is_followed_and_its_posting_replaces_the_alert_line_when_the_title_matches(self):
        linear = fixture("ashby_linear")
        posting = F.parse_ashby(linear, {"slug": "linear", "name": "Linear"})[0]
        text = sample_text().replace("Founding GTM Engineer - Concourse", f"{posting['title']} - Linear")
        raw = raw_reply(PROTON, ALERTS_INBOX, "Fw: New Jobs on Tech Jobs for Good", "", "<fwd-7@example.test>")
        raw = raw.replace(b"\n\n", b"\n\n" + text.encode("utf-8"), 1)  # the alert's own text, real but for this one line
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.json")
            fake = FakeBoards({F.board_url("ashby", "linear"): linear})
            result = self.read({7: raw}, path, fake)
        urls = {j["url"] for j in result["jobs"]}
        self.assertIn(posting["url"], urls)  # the employer's own posting is scored
        self.assertFalse(any(j.get("alert_only") and j["company"] == "Linear" for j in result["jobs"]))
        self.assertTrue(any("Employer board followed from an alert: Linear (Ashby)" in n
                            for n in result["notes"]))

    def test_a_followed_board_is_named_in_one_digest_only(self):
        linear = fixture("ashby_linear")
        text = sample_text().replace("Founding GTM Engineer - Concourse", "Software Engineer - Linear")
        raw = raw_reply(PROTON, ALERTS_INBOX, "Fw: New Jobs on Tech Jobs for Good", "", "<fwd-8@example.test>")
        raw = raw.replace(b"\n\n", b"\n\n" + text.encode("utf-8"), 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.json")
            first = self.read({8: raw}, path, FakeBoards({F.board_url("ashby", "linear"): linear}))
            A.finish_alerts(first)  # the digest was sent
            later = self.read({8: raw}, path, FakeBoards({F.board_url("ashby", "linear"): linear}))
            followed = [b["slug"] for b in A.with_followed({}, A.load_state(path))["ashby"]]
        self.assertTrue(any("followed from an alert" in n for n in first["notes"]))
        self.assertFalse(any("followed from an alert" in n for n in later["notes"]))
        self.assertEqual(followed, ["linear"])

    def test_a_failed_lookup_is_not_recorded_so_the_next_run_asks_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.json")
            failing = FakeBoards(failing=[F.board_url(k, "waterproject") for k in A.BOARD_KINDS])
            result = self.read({9: sample_raw()}, path, failing)
            self.assertNotIn("waterproject", A.load_state(path)["employers"])
            retry = FakeBoards()
            self.read({9: sample_raw()}, path, retry)
            self.assertTrue(any(A.employer_slug("The Water Project") in u for u in retry.requested))
        self.assertTrue(result["jobs"])

    def test_an_alert_read_failure_is_not_marked_done(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.json")
            result = self.read({9: sample_raw()}, path, FakeBoards())
            self.assertTrue(result["pending"])
            self.assertEqual(A.load_state(path)["seen_ids"], [])  # done only after finish_alerts

    def test_a_followed_board_is_still_read_on_a_run_that_could_not_read_the_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.json")
            state = {"employers": {}, "followed": []}
            A.follow(state, {"kind": "ashby", "slug": "concourse", "name": "Concourse"}, "2026-11-01")
            A.save_state(state, path)
            watch = A.watch_for_run(path)
        self.assertIn("concourse", [b["slug"] for b in watch["ashby"]])

    def test_a_failed_alert_read_is_one_digest_line_and_does_not_stop_the_run(self):
        class DownBox:
            def fetch_alerts(self, known_ids):
                raise OSError("the alerts inbox did not answer")

        result = daily.read_alerts_safely(DownBox(), "2026-11-01")
        self.assertEqual(result["jobs"], [])
        self.assertEqual(len(result["notes"]), 1)
        self.assertIn("Job alerts were not read this run: OSError", result["notes"][0])
        self.assertFalse(result.get("path"))  # no path, so nothing is marked done after the digest is sent

    def test_the_reader_is_off_unless_the_settings_turn_it_on(self):
        self.assertFalse(A.enabled({"sources": {"boards": True}}))
        self.assertFalse(A.enabled({}))
        self.assertTrue(A.enabled({"sources": {"tech_jobs_for_good": True}}))


LINKEDIN_SAMPLE = os.path.join(HERE, "fixtures", "linkedin_alert_forward.eml")  # redacted: Sam's alert, hand-forwarded
CARE_ACCESS_BOARD = F.board_url("greenhouse", "careaccess")
PAT_ADDRESS, SAM_ADDRESS = DIGEST_ADDRESS, "sam@example.test"  # the redacted digest addresses of the fixtures
ALERT_TO_SAM = b"sample.alerts+sam@example.test"


def linkedin_raw():
    with open(LINKEDIN_SAMPLE, "rb") as f:
        return f.read()


def linkedin_text():
    return email.message_from_bytes(linkedin_raw(), policy=email.policy.default).get_body(
        preferencelist=("plain",)).get_content()


def person(name, digest_to, tag, **sources):
    """A routing entry as person_entry builds it from a folder's settings."""
    return {"name": name, "digest_to": digest_to, "alert_tag": tag, "sources": sources}


PAT = person("pat", PAT_ADDRESS, "pat", tech_jobs_for_good=True, linkedin_alerts=True)
SAM = person("sam", SAM_ADDRESS, "sam", linkedin_alerts=True)
SAM_ALL_KINDS = person("sam", SAM_ADDRESS, "sam", tech_jobs_for_good=True, linkedin_alerts=True)
EVERYONE = [PAT, SAM]


class LinkedInAlerts(unittest.TestCase):
    def test_each_job_block_of_the_saved_alert_is_one_job_with_its_clean_link_and_sent_date(self):
        text = linkedin_text()
        ids = set(re.findall(r"/jobs/view/(\d+)/", text))  # counted from the email itself
        jobs = A.linkedin_jobs(text, A.sent_on(text, ""))
        self.assertEqual({j["key"].split(":", 1)[1] for j in jobs}, {f"{i}" for i in ids})
        self.assertEqual(len(jobs), len(ids))
        for job in jobs:
            self.assertEqual(job["source"], "linkedin-alert")
            self.assertRegex(job["url"], r"^https://www\.linkedin\.com/jobs/view/\d+/$")  # no tracking part
            self.assertEqual(job["posted"], "2026-10-31")  # the forward's own date line
            self.assertEqual(job["pay_hint"], "")  # LinkedIn gives no pay

    def test_the_company_location_and_title_come_from_the_job_block(self):
        jobs = A.linkedin_jobs(linkedin_text(), "2026-10-31")
        by_title = {j["title"]: j for j in jobs}
        self.assertEqual(set(by_title), {"Research and Program Associate", "NBS Follow Up and Education Specialist",
                                         "Director, Community Strategy & Operations"})
        care = by_title["Director, Community Strategy & Operations"]
        self.assertEqual((care["company"], care["location"]), ("Care Access", "United States (Remote)"))
        self.assertEqual(care["url"], "https://www.linkedin.com/jobs/view/4483499545/")

    def test_a_gmail_forward_date_line_is_the_sent_date(self):
        self.assertEqual(A.sent_on("Date: Sat, Oct 31, 2026 at 2:45 PM\n", ""), "2026-10-31")
        self.assertEqual(A.sent_on("", "Sun, 01 Nov 2026 18:01:15 -0700"), "2026-11-01")  # no date line: the header

    def test_the_alert_is_recognised_as_linkedin_mail_and_its_plus_tag_is_read(self):
        item = mail.parse_reply(3, linkedin_raw(), ALERTS_INBOX)
        self.assertEqual((item["alert"], item["alert_kind"], item["alert_tag"]), (True, "linkedin", "sam"))

    def test_the_tag_is_the_plus_part_of_the_address_and_nothing_else(self):
        self.assertEqual(mail.tag_of("sample.alerts+sam@example.test"), "sam")
        self.assertIsNone(mail.tag_of("sample.alerts@example.test"))
        self.assertIsNone(mail.tag_of(None))

    def test_each_person_has_their_own_tag_and_sam_reads_linkedin_alerts(self):
        entries = {e["name"]: e for e in A.everyone_entries()}
        self.assertEqual((entries["pat"]["alert_tag"], entries["sam"]["alert_tag"]), ("pat", "sam"))
        self.assertTrue(entries["sam"]["sources"].get("linkedin_alerts"))


class Routing(unittest.TestCase):
    def read(self, raws, me, everyone, fetch=None):
        with tempfile.TemporaryDirectory() as tmp:
            return A.read_new_alerts(FakeAlertBox(raws), "2026-11-02", fetch=fetch or FakeBoards(),
                                     path=os.path.join(tmp, "a.json"), me=me, everyone=everyone)

    def test_an_alert_tagged_plus_sam_is_read_in_sam_s_run_only(self):
        raws = {3: linkedin_raw()}
        self.assertEqual(len(self.read(raws, SAM, EVERYONE)["jobs"]), 3)
        self.assertEqual(self.read(raws, PAT, EVERYONE)["jobs"], [])  # Pat's run has LinkedIn on, still not his

    def test_a_tech_jobs_for_good_alert_tagged_plus_pat_is_read_in_pats_run_only(self):
        raw = sample_raw().replace(b"alerts@example.test", b"sample.alerts+pat@example.test")
        self.assertTrue(self.read({9: raw}, PAT, EVERYONE)["jobs"])
        self.assertEqual(self.read({9: raw}, SAM_ALL_KINDS, [PAT, SAM_ALL_KINDS])["jobs"], [])

    def test_an_untagged_alert_hand_forwarded_from_sam_s_digest_address_is_hers(self):
        raw = linkedin_raw().replace(ALERT_TO_SAM, b"sample.alerts@example.test")
        self.assertTrue(self.read({3: raw}, SAM, EVERYONE)["jobs"])
        self.assertEqual(self.read({3: raw}, PAT, EVERYONE)["jobs"], [])

    def test_an_untagged_alert_from_nobody_in_particular_goes_to_everyone_who_turned_its_kind_on(self):
        raw = linkedin_raw().replace(ALERT_TO_SAM, b"sample.alerts@example.test").replace(
            b"From: Sam Example <sam@example.test>", b"From: Someone Else <someone@example.test>")
        self.assertEqual(len(self.read({3: raw}, SAM, EVERYONE)["jobs"]), 3)
        self.assertEqual(len(self.read({3: raw}, PAT, EVERYONE)["jobs"]), 3)

    def test_an_untagged_tech_jobs_for_good_forward_from_pat_s_address_stays_his(self):
        raw = sample_raw()  # Pat's own hand-forward, no tag
        self.assertTrue(self.read({9: raw}, PAT, [PAT, SAM_ALL_KINDS])["jobs"])
        self.assertEqual(self.read({9: raw}, SAM_ALL_KINDS, [PAT, SAM_ALL_KINDS])["jobs"], [])

    def test_a_person_whose_settings_turn_the_kind_off_does_not_read_it_even_when_it_is_routed_to_them(self):
        sam_no_linkedin = person("sam", SAM_ADDRESS, "sam")
        self.assertEqual(self.read({3: linkedin_raw()}, sam_no_linkedin, [PAT, sam_no_linkedin])["jobs"], [])

    def test_a_routed_alert_read_in_the_right_run_is_marked_done_only_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sam.json")
            result = A.read_new_alerts(FakeAlertBox({3: linkedin_raw()}), "2026-11-02", fetch=FakeBoards(),
                                       path=path, me=SAM, everyone=EVERYONE)
            self.assertEqual(len(result["pending"]), 1)
            A.finish_alerts(result)
            self.assertEqual(A.load_state(path)["seen_ids"], result["pending"])

    def test_mail_routed_to_someone_else_is_done_for_this_run_too_so_it_is_not_fetched_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pat.json")
            result = A.read_new_alerts(FakeAlertBox({3: linkedin_raw()}), "2026-11-02", fetch=FakeBoards(),
                                       path=path, me=PAT, everyone=EVERYONE)
            self.assertEqual(result["jobs"], [])
            A.finish_alerts(result)
            self.assertEqual(A.load_state(path)["seen_ids"], result["pending"])
            self.assertEqual(len(result["pending"]), 1)

    def test_a_hand_forward_of_a_linkedin_alert_from_a_digest_address_is_never_a_reply(self):
        imap = FakeIMAP("imap.gmail.com", 993, search_uids=[3], raw={3: linkedin_raw().replace(ALERT_TO_SAM, b"sample.alerts@example.test")})
        box = mail.Mailbox(ALERTS_INBOX, SECRET, SAM_ADDRESS, imap_factory=lambda h, p, timeout=None: imap)
        state = {"picks": {}, "digests": {}, "replies": {"last_uid": 0}, "verdicts": []}
        self.assertEqual(P.process_replies(box, state, "2026-11-02"), [])
        self.assertEqual(state["replies"]["last_uid"], 3)


class DefaultRouting(unittest.TestCase):
    def test_a_run_reads_its_own_alerts_using_the_settings_in_people(self):
        saved = F.PERSON
        try:
            with tempfile.TemporaryDirectory() as tmp:
                F.use_person("sam")
                sam = A.read_new_alerts(FakeAlertBox({3: linkedin_raw()}), "2026-11-02", fetch=FakeBoards(),
                                          path=os.path.join(tmp, "k.json"))
                F.use_person("pat")
                pat = A.read_new_alerts(FakeAlertBox({3: linkedin_raw()}), "2026-11-02", fetch=FakeBoards(),
                                        path=os.path.join(tmp, "j.json"))
        finally:
            F.use_person(saved)
        self.assertEqual(len(sam["jobs"]), 3)  # the alert is tagged +sam: her run reads it
        self.assertEqual(pat["jobs"], [])


class LinkedInRules(unittest.TestCase):
    def jobs(self):
        return [{**j, "via_alert": True} for j in A.linkedin_jobs(linkedin_text(), "2026-10-31")]

    def sam_rules(self):
        return F.load_json(os.path.join(F.PEOPLE_DIR, "sam", "settings.json"))["rules"]

    def test_sam_s_alert_jobs_skip_the_title_and_level_rules(self):
        rules = self.sam_rules()
        self.assertEqual(rules.get("alert_title_level"), "skip")
        for job in self.jobs():
            reason = F.check_rules(job, rules)[1]
            self.assertNotIn(reason, ("title not a target role",) + (f"level outside {rules['level_label']}",))

    def test_without_the_skip_the_same_jobs_are_dropped_by_title_as_before(self):
        rules = {**self.sam_rules(), "alert_title_level": "apply"}
        care = next(j for j in self.jobs() if j["company"] == "Care Access")
        self.assertEqual(F.check_rules(care, rules)[:2], (False, "title not a target role"))

    def test_the_skip_is_for_alert_jobs_only(self):
        rules = self.sam_rules()
        plain = {**self.jobs()[0], "via_alert": False}
        self.assertEqual(F.check_rules(plain, rules)[1], "title not a target role")

    def test_care_access_passes_the_place_rule_as_a_remote_job(self):
        rules = self.sam_rules()
        care = next(j for j in self.jobs() if j["company"] == "Care Access")
        self.assertTrue(F.check_rules(care, rules)[0])


class LinkedInBoards(unittest.TestCase):
    def test_care_access_is_scored_from_its_public_posting_and_the_others_from_the_alert(self):
        raws = {3: linkedin_raw()}
        fake = FakeBoards({CARE_ACCESS_BOARD: fixture("greenhouse_careaccess")})
        with tempfile.TemporaryDirectory() as tmp:
            result = A.read_new_alerts(FakeAlertBox(raws), "2026-11-02", fetch=fake,
                                       path=os.path.join(tmp, "k.json"), me=SAM, everyone=EVERYONE)
        by_company = {j["company"]: j for j in result["jobs"]}
        self.assertEqual(by_company["Care Access"]["url"], "https://job-boards.greenhouse.io/careaccess/jobs/4474500009")
        self.assertTrue(by_company["Care Access"]["via_alert"])
        self.assertNotIn("alert_only", by_company["Care Access"])
        for company in ("Colorado Health Institute", "Colorado Department of Public Health and Environment"):
            self.assertEqual(by_company[company]["alert_only"], "no public board")
            self.assertTrue(by_company[company]["via_alert"])
        self.assertTrue(any("LinkedIn alerts read this run: 1 email(s) with 3 job(s)." in n for n in result["notes"]))


class LinkedInDigest(unittest.TestCase):
    def test_a_linkedin_job_is_labelled_dated_and_linked_in_the_digest(self):
        job = A.linkedin_jobs(linkedin_text(), "2026-10-31")[0]
        job["alert_only"] = "no public board"
        text = "\n".join(F.render_item(1, scored_row(job)))
        self.assertIn("Source: LinkedIn alert; posted 2026-10-31.", text)
        self.assertIn(f"Link: https://www.linkedin.com/jobs/view/{job['key'].split(':')[1]}/", text)
        self.assertIn("Scored from the alert only: no public board.", text)


def scored_row(job, score=4):
    """The scored row the digest renders, as the scorer leaves it for one posting."""
    return {"job": job, "scored": {"reason": "Fits the build side of the role.", "gaps": "none"},
            "score": score, "place_flags": ["Remote US"], "pay_flags": ["pay not listed"],
            "stack": "Python; no Node.js or TypeScript mentions", "size_guess": "small",
            "product_direction": True}


class Digest(unittest.TestCase):
    def test_an_alert_job_is_labelled_and_marked_when_scored_from_the_alert_only(self):
        job = A.alert_jobs(sample_text(), "2026-10-29")[0]
        job["alert_only"] = "no public board"
        text = "\n".join(F.render_item(1, scored_row(job)))
        self.assertIn("Tech Jobs for Good alert", text)
        self.assertIn("Scored from the alert only: no public board.", text)

    def test_a_board_posting_is_not_marked(self):
        job = F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})[0]
        text = "\n".join(F.render_item(1, scored_row(job)))
        self.assertNotIn("Scored from the alert only", text)


if __name__ == "__main__":
    unittest.main()
