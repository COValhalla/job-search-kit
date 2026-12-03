"""End-to-end tests for the daily run (finder/daily.py) with fake sources, scorer and mailbox.

Intent: the scheduled run emails the digest to Proton; a reply such as "1 yes, 3 no too
senior" is read on the next run and the yes job is saved and drafted; a failed run emails one line
saying what failed. Intent: one morning run goes through
each person in people/ in turn, emails each person's digest to their own address with their name in
the subject, reads each reply only for the person whose address sent it, and a failure for one
person does not stop the other's digest. Postings are the saved real API responses. Nothing is sent,
scored with Claude, or written outside a temporary folder.

Run: python3 finder/test_daily.py
"""

import argparse
import contextlib
import email.policy
import email.utils
import io
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import daily  # noqa: E402
import finder as F  # noqa: E402
import mail  # noqa: E402
import picks as P  # noqa: E402
from test_support import (FakeMailbox, FakeSMTP, SECOND_PERSON, every_link_opens, fixture,  # noqa: E402
                          raw_reply, real_postings, sandbox)

# Sam's real folder, read by path: no person is picked at import, so the finder's own paths stay unset.
SAM_DIR = os.path.join(F.PEOPLE_DIR, "sam")
RULES = F.load_json(os.path.join(SAM_DIR, "settings.json"))["rules"]
REAL_SETTINGS = F.load_json(os.path.join(SAM_DIR, "settings.json"))
REAL_WATCH = F.load_json(os.path.join(SAM_DIR, "watch_list.json"))
SENDER = "sample.alerts@example.test"
SECRET = "abcdefghijklmnop"  # a stand-in app password; the fake mailbox never prints it
SAM_ADDRESS = "sam@example.test"
PAT_ADDRESS = "pat@example.test"


def passing_postings(count):
    """Real postings that pass the free rules, so the scorer sees them."""
    out = [j for j in real_postings() if F.check_rules(j, RULES)[0]]
    if len(out) < count:
        raise AssertionError(f"the saved fixtures give {len(out)} postings that pass the rules; need {count}")
    return out[:count]


def fake_score(profile, verdicts, batch, settings):
    results = {j["key"]: {"key": j["key"], "score": 4, "reason": "Fits the build side of the role.",
                          "gaps": "none", "product_direction": True, "size_guess": "small",
                          "north_of_6th": "not_applicable", "mission": False} for j in batch}
    return results, {}, 0.0


def fake_draft(folder):
    with open(os.path.join(P.JOBS_DIR, folder, "cv.yaml"), "w", encoding="utf-8") as f:
        f.write("cv:\n  name: Sam Example\n")


def fake_render(folder):
    with open(os.path.join(P.JOBS_DIR, folder, "Sam_Example_CV.pdf"), "wb") as f:
        f.write(b"%PDF-1.4 test")


class DailyRun(unittest.TestCase):
    def run_day(self, box, day, fetch=None):
        """One daily run against the fake mailbox, with fetch and scoring faked."""
        jobs = passing_postings(2)
        fetch_result = fetch if fetch is not None else (jobs, [])
        with mock.patch.object(mail.Mailbox, "from_settings", lambda settings: box), \
                mock.patch.object(F, "fetch_all", return_value=fetch_result), \
                mock.patch.object(F, "score_batch", side_effect=fake_score), \
                mock.patch.object(F, "build_profile", return_value="PROFILE"), \
                mock.patch.object(P, "draft_cv", side_effect=fake_draft), \
                mock.patch.object(P, "render_pdf", side_effect=fake_render):
            # Sam's folder only: people/ now holds Sam's live folder too.
            return daily.main(["--date", day, "--person", "sam"])

    def test_digest_then_a_reply_saves_the_yes_job_and_drafts_it(self):
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp, SECOND_PERSON) as jobs:
            box = FakeMailbox()
            self.assertEqual(self.run_day(box, "2026-11-01"), 0)
            self.assertEqual(len(box.sent), 1)
            digest = box.sent[0]
            self.assertTrue(digest["subject"].startswith("Job digest 2026-11-01 for Sam Example: 2 new"))
            self.assertIn("1. ", digest["body"])
            self.assertIn("1 yes, 3 no too senior", digest["body"])  # how to reply is in the email

            box.replies = [{"uid": 4, "from": "sam@example.test", "subject": "Re: Job digest",
                            "message_id": "<r4@example.test>", "in_reply_to": digest["message_id"],
                            "references": digest["message_id"],
                            "text": "1 yes, 2 no too senior\n\nOn Sun, Nov 1, 2026 at 6:31 AM, Jobs wrote:\n> 1. x"}]
            self.assertEqual(self.run_day(box, "2026-11-02"), 0)
            second = box.sent[1]
            self.assertIn("saved as jobs/", second["body"])
            self.assertIn("draft cv.yaml and PDF made, not committed", second["body"])

            folders = [d for d in os.listdir(jobs) if os.path.isdir(os.path.join(jobs, d))]
            self.assertEqual(len(folders), 1)
            folder = os.path.join(jobs, folders[0])
            self.assertTrue(os.path.exists(os.path.join(folder, "cv.yaml")))
            self.assertTrue(os.path.exists(os.path.join(folder, "Sam_Example_CV.pdf")))
            self.assertTrue(os.path.exists(os.path.join(folder, f"{folders[0]}.md")))

            verdicts = F.load_verdicts()
            self.assertEqual([(v["verdict"], v["reason"]) for v in verdicts], [("yes", ""), ("no", "too senior")])
            self.assertEqual(P.load_state()["replies"]["last_uid"], 4)

    def test_a_reply_is_read_once(self):
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp, SECOND_PERSON):
            box = FakeMailbox()
            self.run_day(box, "2026-11-01")
            box.replies = [{"uid": 4, "from": "sam@example.test", "subject": "Re",
                            "message_id": "<r4@example.test>", "in_reply_to": box.sent[0]["message_id"],
                            "references": box.sent[0]["message_id"], "text": "2 no too senior"}]
            self.run_day(box, "2026-11-02")
            self.run_day(box, "2026-11-03")
            self.assertEqual(len(F.load_verdicts()), 1)

    def test_a_failed_run_emails_one_line_saying_what_failed(self):
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp, SECOND_PERSON):
            box = FakeMailbox()
            code = self.run_day(box, "2026-11-03", fetch=([], ["boards: ConnectionError: timed out"]))
            self.assertEqual(code, 1)
            self.assertEqual(len(box.sent), 1)
            self.assertEqual(box.sent[0]["subject"], "Job finder did not run on 2026-11-03 for Sam Example")
            body = box.sent[0]["body"].strip()
            self.assertEqual(body.count("\n"), 0)  # one line
            self.assertIn("no job source answered", body)
            self.assertIn("boards: ConnectionError", body)
            self.assertIn("Sam Example", body)

    def test_no_mailbox_is_a_clear_failure_and_sends_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp, SECOND_PERSON), \
                mock.patch.object(mail.Mailbox, "from_settings",
                                  side_effect=mail.MailError("the alerts inbox is not set up yet")), \
                mock.patch.object(F, "fetch_all") as fetch:
            self.assertEqual(daily.main(["--date", "2026-11-04"]), 1)
            fetch.assert_not_called()

    def test_no_send_prints_the_email_and_reads_no_replies(self):
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp, SECOND_PERSON) as jobs, \
                mock.patch.object(F, "fetch_all", return_value=(passing_postings(1), [])), \
                mock.patch.object(F, "score_batch", side_effect=fake_score), \
                mock.patch.object(F, "build_profile", return_value="PROFILE"), \
                mock.patch("builtins.print") as printed:
            self.assertEqual(daily.main(["--date", "2026-11-05", "--no-send", "--person", "sam"]), 0)
            self.assertEqual(os.listdir(jobs), [])  # no draft or job folder
            self.assertEqual(F.load_seen()["jobs"], {})  # the next real run still sees these postings
        self.assertTrue(any("Job digest 2026-11-05" in str(c.args[0]) for c in printed.call_args_list))


# ---------------------------------------------------------------- two people in one morning run

PERSON_GLOBALS = ("PERSON", "PERSON_DIR", "SETTINGS_PATH", "WATCH_PATH", "SEEN_PATH", "VERDICTS_PATH", "OUT_DIR")
PICK_GLOBALS = ("PICKS_PATH", "DIGESTS_PATH", "REPLIES_PATH", "JOBS_DIR")


@contextlib.contextmanager
def two_people(tmp):
    """people/sam and people/pat in a temporary folder, with the same search rules and each their own
    digest address. The finder's and picks' person paths are put back when the test ends. No posting
    link is opened: every link answers as a live one."""
    people_dir = os.path.join(tmp, "people")
    for name, address, full_name in (("sam", SAM_ADDRESS, "Sam Example"), ("pat", PAT_ADDRESS, "Pat Example")):
        folder = os.path.join(people_dir, name)
        os.makedirs(folder)
        F.save_json(os.path.join(folder, "settings.json"),
                    dict(REAL_SETTINGS, name=full_name, mail={"digest_to": address}))
        F.save_json(os.path.join(folder, "watch_list.json"), REAL_WATCH)
    # No person is in use at the start, so every run points the paths at its own folder in people_dir;
    # otherwise the finder would keep the project's own people/sam and write into it.
    with mock.patch.multiple(F, PEOPLE_DIR=people_dir, **{n: None for n in PERSON_GLOBALS}), \
            mock.patch.object(F, "open_link", every_link_opens), \
            mock.patch.multiple(P, **{n: None for n in PICK_GLOBALS}):
        yield people_dir


class Inbox:
    """The alerts inbox the two people write to and the digests come from. IMAP SEARCH honors FROM
    and the UID range, as the real server does, so each person's run sees only their own replies."""

    def __init__(self):
        self.messages = []  # (uid, raw message)

    def add(self, sender, subject, text, message_id, in_reply_to=None):
        uid = len(self.messages) + 1
        self.messages.append((uid, raw_reply(sender, SENDER, subject, text, message_id, in_reply_to)))
        return uid

    def add_raw(self, raw):
        uid = len(self.messages) + 1
        self.messages.append((uid, raw))
        return uid

    def factory(self, host, port, timeout=None):
        return InboxSession(self)


class InboxSession:
    def __init__(self, inbox):
        self.inbox = inbox

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        pass

    def select(self, box, readonly=False):
        return "OK", [b""]

    def uid(self, command, *args):
        if command == "SEARCH":
            if len(args) == 5:  # a reply search: args are None, "FROM", '"address"', "UID", "from:*"
                sender, low = args[2].strip('"').lower(), int(args[4].split(":")[0])
                hits = [uid for uid, raw in self.inbox.messages if uid >= low and sender_of(raw) == sender]
            else:  # an alert search: args are None, "FROM" or "BODY", and a quoted text, which the real server matches as a substring
                key, text = args[1], args[2].strip('"').lower()
                hits = [uid for uid, raw in self.inbox.messages
                        if text in (sender_of(raw) if key == "FROM" else raw.decode("utf-8", "replace").lower())]
            return "OK", [b" ".join(str(u).encode() for u in hits)]
        if command == "FETCH":
            raw = dict(self.inbox.messages)[int(args[0])]
            return "OK", [(b"header", raw), b")"]
        raise AssertionError(f"unexpected IMAP command {command}")


def linkedin_raw():
    """The redacted saved copy of Sam's LinkedIn alert (finder/fixtures/linkedin_alert_forward.eml)."""
    with open(os.path.join(HERE, "fixtures", "linkedin_alert_forward.eml"), "rb") as f:
        return f.read()


def sender_of(raw):
    return email.utils.parseaddr(email.message_from_bytes(raw, policy=email.policy.default)["From"])[1].lower()


class MorningRun(unittest.TestCase):
    """Runs daily.main for every person with a real Mailbox on fake SMTP and IMAP, so digests and
    replies travel the same code path as the real run."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.smtp = FakeSMTP("smtp.gmail.com", 465)
        self.inbox = Inbox()
        ctx = two_people(self.tmp)
        self.people_dir = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def make_box(self, settings):
        return mail.Mailbox(SENDER, SECRET, settings["mail"]["digest_to"],
                            smtp_factory=lambda host, port, timeout=None: self.smtp,
                            imap_factory=self.inbox.factory)

    def morning(self, day, args=(), fetch=None, from_settings=None):
        """One morning run for everyone in people/ (or the --person given). fetch(settings) returns
        the postings and errors for one person; from_settings builds each person's mailbox."""
        jobs = passing_postings(2)
        fetch = fetch or (lambda settings: (jobs, []))
        with mock.patch.object(mail.Mailbox, "from_settings", side_effect=from_settings or self.make_box), \
                mock.patch.object(F, "fetch_all", side_effect=lambda settings, watch: fetch(settings)), \
                mock.patch.object(F, "score_batch", side_effect=fake_score), \
                mock.patch.object(F, "build_profile", return_value="PROFILE"), \
                mock.patch.object(P, "draft_cv", side_effect=fake_draft), \
                mock.patch.object(P, "render_pdf", side_effect=fake_render):
            return daily.main(["--date", day, *args])

    def digest_for(self, address):
        return [m for m in self.smtp.messages if m["To"] == address][-1]

    def body_for(self, address):
        return self.digest_for(address).get_content()

    def verdicts_of(self, name):
        return F.load_json(os.path.join(self.people_dir, name, "state", "verdicts.json"))

    def test_each_person_gets_their_own_digest_at_their_own_address(self):
        self.assertEqual(self.morning("2026-11-01"), 0)
        self.assertCountEqual([m["To"] for m in self.smtp.messages], [SAM_ADDRESS, PAT_ADDRESS])
        self.assertEqual({m["From"] for m in self.smtp.messages}, {SENDER})
        self.assertTrue(self.digest_for(SAM_ADDRESS)["Subject"].startswith(
            "Job digest 2026-11-01 for Sam Example: 2 new"))
        self.assertTrue(self.digest_for(PAT_ADDRESS)["Subject"].startswith(
            "Job digest 2026-11-01 for Pat Example: 2 new"))

    def test_a_reply_from_each_person_is_matched_to_that_persons_digest(self):
        self.morning("2026-11-01")
        sam_digest = self.digest_for(SAM_ADDRESS)["Message-ID"]
        pat_digest = self.digest_for(PAT_ADDRESS)["Message-ID"]
        self.inbox.add(SAM_ADDRESS, "Re: Job digest", "1 yes\n\nOn Sun, Nov 1, 2026, Jobs wrote:\n> 1. x",
                       "<sam-reply@example.test>", in_reply_to=sam_digest)
        self.inbox.add(PAT_ADDRESS, "Re: Job digest", "2 no too senior", "<pat-reply@example.test>",
                       in_reply_to=pat_digest)

        self.assertEqual(self.morning("2026-11-02"), 0)

        self.assertIn("saved as jobs/", self.body_for(SAM_ADDRESS))
        self.assertIn("no, because too senior, noted", self.body_for(PAT_ADDRESS))
        self.assertEqual([(v["verdict"], v["reason"]) for v in self.verdicts_of("sam")], [("yes", "")])
        self.assertEqual([(v["verdict"], v["reason"]) for v in self.verdicts_of("pat")], [("no", "too senior")])
        self.assertEqual(len(os.listdir(os.path.join(self.people_dir, "sam", "jobs"))), 1)
        self.assertFalse(os.path.exists(os.path.join(self.people_dir, "pat", "jobs")))

    def test_a_linkedin_alert_tagged_for_pat_reaches_only_pats_digest(self):
        # Both people's settings turn LinkedIn alerts on. The alert is tagged +pat, so only Pat's run reads
        # it; Pat's own rules skip the title and level check for alert jobs. Of the three alert jobs, the two
        # in Denver are outside Pat's commute area, so only the remote Care Access posting reaches Pat.
        for name, tag in (("pat", "pat"), ("sam", "sam")):
            path = os.path.join(self.people_dir, name, "settings.json")
            settings = F.load_json(path)
            settings["sources"]["linkedin_alerts"] = True
            settings["mail"]["alert_tag"] = tag
            if name == "pat":
                settings["rules"]["alert_title_level"] = "skip"
            F.save_json(path, settings)
        raw = linkedin_raw().replace(b"sample.alerts+sam@example.test", b"sample.alerts+pat@example.test")
        self.inbox.add_raw(raw)

        def no_boards(url):  # every employer is looked up and has no public board
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

        with mock.patch.object(F, "get_json", side_effect=no_boards):
            self.assertEqual(self.morning("2026-11-06"), 0)

        pat_body = self.body_for(PAT_ADDRESS)
        self.assertEqual(pat_body.count("Source: LinkedIn alert; posted 2026-10-31."), 1)
        self.assertIn("Care Access", pat_body)
        self.assertNotIn("Colorado Health Institute", pat_body)
        sam_body = self.body_for(SAM_ADDRESS)
        self.assertNotIn("LinkedIn alert", sam_body)
        self.assertNotIn("Care Access", sam_body)

    def test_a_reply_to_someone_elses_digest_is_ignored(self):
        self.morning("2026-11-01")
        sam_digest = self.digest_for(SAM_ADDRESS)["Message-ID"]
        self.inbox.add(PAT_ADDRESS, "Re: Job digest", "1 yes", "<pat-quotes-sam@example.test>",
                       in_reply_to=sam_digest)

        self.morning("2026-11-02")

        self.assertIn("did not answer a digest this finder sent, so it was ignored",
                      self.body_for(PAT_ADDRESS))
        self.assertEqual(self.verdicts_of("sam"), [])
        self.assertEqual(self.verdicts_of("pat"), [])

    def test_a_failure_for_one_person_does_not_stop_the_other_digest(self):
        def fetch(settings):
            if settings["mail"]["digest_to"] == PAT_ADDRESS:
                return [], ["boards: ConnectionError: timed out"]
            return passing_postings(2), []

        self.assertEqual(self.morning("2026-11-03", fetch=fetch), 1)

        self.assertTrue(self.digest_for(SAM_ADDRESS)["Subject"].startswith(
            "Job digest 2026-11-03 for Sam Example"))
        failure = self.digest_for(PAT_ADDRESS)
        self.assertEqual(failure["Subject"], "Job finder did not run on 2026-11-03 for Pat Example")
        self.assertIn("no job source answered", self.body_for(PAT_ADDRESS))

    def test_a_person_whose_mailbox_fails_is_skipped_and_the_other_still_gets_a_digest(self):
        def mailbox_for(settings):
            if settings["mail"]["digest_to"] == PAT_ADDRESS:
                raise mail.MailError("no app password for the alerts inbox in the keychain")
            return self.make_box(settings)

        self.assertEqual(self.morning("2026-11-04", from_settings=mailbox_for), 1)
        self.assertEqual([m["To"] for m in self.smtp.messages], [SAM_ADDRESS])

    def test_a_digest_address_shared_by_two_people_sends_nothing_and_says_why(self):
        F.save_json(os.path.join(self.people_dir, "pat", "settings.json"),
                    dict(REAL_SETTINGS, name="Pat Example", mail={"digest_to": SAM_ADDRESS}))
        fetched = []

        with mock.patch("sys.stderr") as err:
            code = self.morning("2026-11-05", fetch=lambda settings: fetched.append(settings) or ([], []))

        self.assertEqual(code, 1)
        self.assertEqual(fetched, [])
        self.assertEqual(self.smtp.messages, [])
        self.assertTrue(any("also used by another person" in str(c.args[0]) for c in err.write.call_args_list))

    def test_the_person_option_runs_only_that_folder(self):
        self.assertEqual(self.morning("2026-11-06", args=("--person", "pat")), 0)
        self.assertEqual([m["To"] for m in self.smtp.messages], [PAT_ADDRESS])

    def test_an_unknown_person_is_refused_and_nothing_runs(self):
        fetched = []
        self.assertEqual(self.morning("2026-11-07", args=("--person", "nobody"),
                                      fetch=lambda settings: fetched.append(settings) or ([], [])), 1)
        self.assertEqual(fetched, [])
        self.assertEqual(self.smtp.messages, [])


class AppDigest(unittest.TestCase):
    """A person whose digest_by is "app" gets the digest as a file the chat shows, not as mail. Intent:
    the in-app digest is written to out/digest-<day>.md, a failed run writes one line there, and picks
    typed in the chat apply to the newest in-app digest."""

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="app-digest-")
        self.addCleanup(shutil.rmtree, tmp, True)
        ctx = sandbox(tmp, SECOND_PERSON)
        self.jobs = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.out_dir = F.OUT_DIR
        self.settings = dict(REAL_SETTINGS, digest_by="app")

    def run_app(self, fetch_result=None, day="2026-11-07", no_send=False):
        args = argparse.Namespace(no_send=no_send)
        fetch_result = fetch_result if fetch_result is not None else (passing_postings(2), [])
        with mock.patch.object(F, "fetch_all", return_value=fetch_result), \
                mock.patch.object(F, "score_batch", side_effect=fake_score), \
                mock.patch.object(F, "build_profile", return_value="PROFILE"), \
                mock.patch.object(P, "draft_cv", side_effect=fake_draft), \
                mock.patch.object(P, "render_pdf", side_effect=fake_render), \
                mock.patch.object(mail.Mailbox, "from_settings") as mailbox, \
                contextlib.redirect_stdout(io.StringIO()):
            code = daily.run_person_in_app(args, day, "Sam Example", self.settings)
        mailbox.assert_not_called()
        return code

    def test_the_digest_is_written_to_the_out_folder_and_no_mail_is_opened(self):
        self.assertEqual(self.run_app(), 0)
        path = os.path.join(self.out_dir, "digest-2026-11-07.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("1. ", text)
        self.assertIn("2. ", text)

    def test_a_practice_run_writes_no_digest_file(self):
        self.assertEqual(self.run_app(no_send=True), 0)
        self.assertFalse(os.path.exists(os.path.join(self.out_dir, "digest-2026-11-07.md")))

    def test_digest_mode_reads_email_by_default_and_app_when_set(self):
        self.assertEqual(daily.digest_mode({}), "email")
        self.assertEqual(daily.digest_mode({"digest_by": "app"}), "app")

    def test_any_other_digest_setting_is_refused_with_a_clear_message(self):
        with self.assertRaisesRegex(ValueError, "digest_by in settings.json is 'sms'"):
            daily.digest_mode({"digest_by": "sms"})

    def test_a_failed_app_run_writes_one_line_into_the_digest_file(self):
        self.assertEqual(self.run_app(fetch_result=([], ["boards: ConnectionError: timed out"])), 1)
        path = os.path.join(self.out_dir, "digest-2026-11-07.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("The job finder did not run:", text)
        self.assertIn("no job source answered", text)

    def test_a_failed_run_does_not_replace_a_digest_already_written_that_day(self):
        self.assertEqual(self.run_app(), 0)
        path = os.path.join(self.out_dir, "digest-2026-11-07.md")
        with open(path, encoding="utf-8") as f:
            before = f.read()
        self.assertEqual(self.run_app(fetch_result=([], ["boards: ConnectionError: timed out"])), 1)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    def test_picks_typed_in_the_chat_apply_to_the_newest_app_digest(self):
        self.assertEqual(self.run_app(), 0)
        state = P.load_state()
        lines = P.apply_chat_reply("1 yes, 2 no too senior", state, "2026-11-08")
        P.save_state(state)
        self.assertTrue(any("yes" in line for line in lines), lines)
        self.assertEqual([(v["verdict"], v["reason"]) for v in F.load_verdicts()][-2:],
                         [("yes", ""), ("no", "too senior")])

    def test_picks_before_any_app_digest_change_nothing(self):
        state = P.load_state()
        lines = P.apply_chat_reply("1 yes", state, "2026-11-08")
        self.assertEqual(lines, ["There is no in-app digest yet, so nothing changed."])


if __name__ == "__main__":
    unittest.main(verbosity=2)
