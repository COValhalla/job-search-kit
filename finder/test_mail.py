"""Tests for the alerts inbox connection (finder/mail.py).

Intent: the digest goes from the alerts inbox to the Proton address, a reply such as
"1 yes, 3 no too senior" is read on the next run, and "No password appears in the project, a
command line or a log." Also the setup step: every space is removed from
the app password when it is read back, a scrambled or non-16-letter password is explained plainly,
the address is saved in lowercase, and a refused sign-in prints a plain message, not a traceback.
Connections are fakes; no network and no keychain is touched.

Run: python3 finder/test_mail.py
"""

import contextlib
import imaplib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
import mail  # noqa: E402
import mac_password  # noqa: E402
import setup_mail  # noqa: E402
from test_support import FakeIMAP, FakeSMTP, raw_reply  # noqa: E402

SENDER = "sample.alerts@example.test"
PROTON = "pat@example.test"
SECRET = "abcdefghijklmnop"  # a stand-in app password, 16 letters as Google issues them: it must never appear in output or argv


class SendDigest(unittest.TestCase):
    def setUp(self):
        self.smtp = FakeSMTP("smtp.gmail.com", 465)
        self.box = mail.Mailbox(SENDER, SECRET, PROTON, smtp_factory=lambda h, p, timeout=None: self.smtp)

    def test_digest_goes_from_the_alerts_inbox_to_proton(self):
        mid = self.box.send("Job digest 2026-11-02: 3 new", "1. Product Engineer, Linear\n")
        msg = self.smtp.messages[0]
        self.assertEqual(msg["From"], SENDER)
        self.assertEqual(msg["To"], PROTON)
        self.assertEqual(msg["Subject"], "Job digest 2026-11-02: 3 new")
        self.assertEqual(msg["Message-ID"], mid)
        self.assertIsNone(msg["In-Reply-To"])

    def test_password_goes_to_login_only_and_never_into_the_message(self):
        self.box.send("Job digest", "body")
        self.assertEqual(self.smtp.logins, [(SENDER, SECRET)])
        self.assertNotIn(SECRET, self.smtp.messages[0].as_string())


class ReadPassword(unittest.TestCase):
    def test_password_comes_from_the_keychain_output_not_the_arguments(self):
        seen = {}

        def runner(args, **kwargs):
            seen["args"] = args
            return subprocess.CompletedProcess(args, 0, stdout=SECRET + "\n", stderr="")

        self.assertEqual(mail.read_password(SENDER, runner), SECRET)
        self.assertNotIn(SECRET, " ".join(seen["args"]))
        self.assertIn(mail.KEYCHAIN_SERVICE, seen["args"])

    def test_missing_password_names_the_setup_step_and_no_secret(self):
        def runner(args, **kwargs):
            return subprocess.CompletedProcess(args, 44, stdout="", stderr="not found")

        with self.assertRaises(mail.MailError) as ctx:
            mail.read_password(SENDER, runner)
        self.assertIn("setup_mail.py", str(ctx.exception))

    def test_every_space_is_removed_when_the_password_is_read_back(self):
        # Google shows an app password as four groups of four letters. A copied space can be a
        # non-breaking one, which the keychain hands back as typed.
        def runner(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, stdout="abcd efgh ijkl mnop\n", stderr="")

        self.assertEqual(mail.read_password(SENDER, runner), SECRET)

    def test_a_scrambled_or_wrong_length_password_is_explained_without_the_secret(self):
        # A zero-width space pasted in, the password stored as hex, and a 17-letter value.
        for stored in ["abcd efgh​ijkl mnop", "6162636465666768696a6b6c6d6e6f70", "zyxwvutsrqponmlkj"]:
            with self.subTest(stored=stored):
                def runner(args, **kwargs):
                    return subprocess.CompletedProcess(args, 0, stdout=stored + "\n", stderr="")

                with self.assertRaises(mail.MailError) as ctx:
                    mail.read_password(SENDER, runner)
                message = str(ctx.exception)
                self.assertIn("not 16 letters", message)
                self.assertIn("setup_mail.py", message)
                self.assertNotIn(stored, message)


class ReadReplies(unittest.TestCase):
    def setUp(self):
        self.digest_id = "<digest-1@test.invalid>"
        self.reply_raw = raw_reply(
            PROTON, SENDER, "Re: Job digest 2026-11-01: 10 new",
            "1 yes, 3 no too senior\n\nOn Sun, Nov 1, 2026 at 6:31 AM, Jobs wrote:\n> 1. Product Engineer\n",
            "<reply-5@example.test>", in_reply_to=self.digest_id)
        self.other_raw = raw_reply("recruiter@example.com", SENDER, "Interview?", "Hi there",
                                   "<other-9@example.com>")

    def test_only_new_replies_from_the_digest_address_are_read_and_nothing_is_marked_read(self):
        imap = FakeIMAP("imap.gmail.com", 993, search_uids=[3, 5, 6, 9],
                        raw={6: self.reply_raw, 9: self.other_raw, 3: self.reply_raw, 5: self.reply_raw})
        box = mail.Mailbox(SENDER, SECRET, PROTON, imap_factory=lambda h, p, timeout=None: imap)
        replies = box.fetch_replies(since_uid=5)
        self.assertEqual(imap.selected, ("INBOX", True))  # read-only select
        self.assertEqual(imap.fetched, [6, 9])  # UIDs above 5 only
        self.assertEqual([r["uid"] for r in replies], [6])  # the other sender is dropped
        self.assertEqual(replies[0]["in_reply_to"], self.digest_id)
        self.assertTrue(replies[0]["text"].startswith("1 yes, 3 no too senior"))
        self.assertEqual(replies[0]["from"], PROTON)

    def test_login_uses_the_alerts_inbox_and_its_app_password(self):
        imap = FakeIMAP("imap.gmail.com", 993, search_uids=[], raw={})
        box = mail.Mailbox(SENDER, SECRET, PROTON, imap_factory=lambda h, p, timeout=None: imap)
        self.assertEqual(box.fetch_replies(since_uid=0), [])
        self.assertEqual(imap.login_args, (SENDER, SECRET))


class SetupFlow(unittest.TestCase):
    """The setup script: the password goes through macOS's own prompt, never through
    this script's arguments, and the inbox address is saved outside the repository's settings."""

    def test_setup_saves_the_address_and_the_dialog_password_to_the_keychain(self):
        import tempfile
        from unittest import mock

        import mac_password
        import setup_mail

        saved, prompts = [], []
        with tempfile.TemporaryDirectory() as tmp:
            account = os.path.join(tmp, "mail_account.json")
            smtp_box = FakeIMAP("imap.gmail.com", 993, search_uids=[], raw={})

            def keychain_read(args, **kwargs):
                return subprocess.CompletedProcess(args, 0, stdout=SECRET + "\n", stderr="")

            with mock.patch.object(mac_password, "ask_password",
                                   side_effect=lambda prompt: prompts.append(prompt) or SECRET), \
                    mock.patch.object(mac_password, "save_password",
                                      side_effect=lambda service, acct, pw: saved.append((service, acct, pw)) or True), \
                    mock.patch.object(mail, "ACCOUNT_PATH", account), \
                    mock.patch.object(F, "SETTINGS_PATH", None), \
                    mock.patch("builtins.print"):
                self.assertEqual(setup_mail.main(["--address", SENDER], password_runner=keychain_read,
                                                 imap_factory=lambda h, p, timeout=None: smtp_box), 0)
            with open(account, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), '{\n "sender": "%s"\n}' % SENDER)
        self.assertEqual(saved, [(mail.KEYCHAIN_SERVICE, SENDER, SECRET)])
        self.assertIn(SENDER, prompts[0])
        self.assertEqual(smtp_box.login_args, (SENDER, SECRET))


class KeychainStandIn:
    """Stands in for the macOS keychain: add-generic-password stores the password that was typed under
    its account, and find-generic-password prints it back. The real keychain is never read."""

    def __init__(self, typed):
        self.typed = typed
        self.accounts_added = []
        self.items = {}

    def save(self, service, account, password):
        self.accounts_added.append(account)
        self.items[account] = password
        return True

    def find(self, args, **kwargs):
        account = args[args.index("-a") + 1]
        if account not in self.items:
            return subprocess.CompletedProcess(args, 44, stdout="", stderr="not found")
        return subprocess.CompletedProcess(args, 0, stdout=self.items[account] + "\n", stderr="")


class GmailFake(FakeIMAP):
    """Accepts one sign-in, the alerts inbox with its app password, and refuses any other as Gmail does."""

    def login(self, user, password):
        self.login_args = (user, password)
        if (user, password) != (SENDER, SECRET):
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")


def run_setup(typed_address, keychain, imap):
    """Runs setup_mail.main() as a friend's first run: no settings file exists yet (SETTINGS_PATH is None),
    the dialog and keychain are stand-ins, and the fake Gmail answers. The real read_password and address
    check run. Returns the exit code, what was printed, and the address saved."""
    with tempfile.TemporaryDirectory() as tmp:
        account = os.path.join(tmp, "mail_account.json")
        out = io.StringIO()
        with mock.patch.object(mac_password, "ask_password", return_value=keychain.typed), \
                mock.patch.object(mac_password, "save_password", side_effect=keychain.save), \
                mock.patch.object(mail, "ACCOUNT_PATH", account), \
                mock.patch.object(setup_mail, "HERE", tmp), \
                mock.patch.object(F, "SETTINGS_PATH", None), \
                contextlib.redirect_stdout(out):
            rc = setup_mail.main(["--address", typed_address], password_runner=keychain.find,
                                 imap_factory=lambda h, p, timeout=None: imap)
        with open(account, encoding="utf-8") as f:
            saved = json.load(f)["sender"]
    return rc, out.getvalue(), saved


class SetupSignIn(unittest.TestCase):
    """The setup step: the password's spaces are removed, the address is saved in lowercase, and a
    refused sign-in or a scrambled password is explained in plain words, with no traceback."""

    def test_capitals_and_spaces_as_typed_still_sign_in_and_the_address_is_saved_in_lowercase(self):
        keychain = KeychainStandIn("abcd efgh ijkl mnop")
        imap = GmailFake("imap.gmail.com", 993)
        rc, out, saved = run_setup("Sample.Alerts@example.test", keychain, imap)
        self.assertEqual(rc, 0)
        self.assertEqual(saved, SENDER)
        self.assertEqual(keychain.accounts_added, [SENDER])
        self.assertEqual(imap.login_args, (SENDER, SECRET))
        self.assertIn("answered over IMAP", out)
        self.assertNotIn(SECRET, out)

    def test_a_refused_sign_in_prints_a_plain_message_and_no_traceback(self):
        keychain = KeychainStandIn("zyxwvutsrqponmlk")
        rc, out, _ = run_setup(SENDER, keychain, GmailFake("imap.gmail.com", 993))
        self.assertEqual(rc, 1)
        self.assertIn("Gmail refused", out)
        self.assertIn("setup_mail.py", out)
        self.assertNotIn("Traceback", out)
        self.assertNotIn("zyxwvutsrqponmlk", out)

    def test_a_scrambled_password_is_explained_before_any_sign_in_is_tried(self):
        keychain = KeychainStandIn("abcd efgh​ijkl mnop")
        imap = GmailFake("imap.gmail.com", 993)
        rc, out, _ = run_setup(SENDER, keychain, imap)
        self.assertEqual(rc, 1)
        self.assertIn("not 16 letters", out)
        self.assertNotIn("Traceback", out)
        self.assertIsNone(imap.login_args)


if __name__ == "__main__":
    unittest.main(verbosity=2)
