"""Mail for the daily job finder: the digest and failure emails go out, and each person's replies
come in, through the alerts Gmail inbox that finder/setup_mail.py connects. Standard library only.

The app password is read from the macOS keychain with `security find-generic-password`. It is
never printed, logged, written to a file or put on a command line: setup_mail.py stores it through
a keychain prompt the person types into. Connections are injectable so the tests can use fakes.
"""

import email
import email.policy
import email.utils
import imaplib
import json
import os
import re
import smtplib
import subprocess
from email.message import EmailMessage

HERE = os.path.dirname(os.path.abspath(__file__))
ACCOUNT_PATH = os.path.join(HERE, "state", "mail_account.json")
KEYCHAIN_SERVICE = "job-search-kit job finder"
SECURITY = "/usr/bin/security"
SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465
IMAP_HOST, IMAP_PORT = "imap.gmail.com", 993


class MailError(Exception):
    """The alerts inbox cannot be used; the message says what to do, and never holds a secret."""


def load_account():
    """The alerts inbox address, written by setup_mail.py. Kept out of the repository's settings."""
    if not os.path.exists(ACCOUNT_PATH):
        raise MailError("the alerts inbox is not set up yet; run finder/setup_mail.py")
    with open(ACCOUNT_PATH, encoding="utf-8") as f:
        return json.load(f)["sender"]


def read_password(account, runner=subprocess.run):
    """The app password from the keychain. The password travels only on the command's output."""
    proc = runner([SECURITY, "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"],
                  capture_output=True, text=True)
    if proc.returncode != 0:
        raise MailError("no app password for the alerts inbox in the keychain; run finder/setup_mail.py")
    # Google shows the password in groups with spaces, and a copied space can be a non-breaking one.
    password = "".join(proc.stdout.split())
    if not re.fullmatch(r"[A-Za-z]{16}", password):
        raise MailError("the app password in the keychain is not 16 letters, so it was probably mistyped "
                        "or scrambled; run finder/setup_mail.py and type the 16 letters by hand, with no spaces")
    return password


def header_text(msg, name):
    value = msg.get(name)
    return str(value).strip() if value else ""


class Mailbox:
    def __init__(self, sender, password, digest_to, smtp_factory=smtplib.SMTP_SSL, imap_factory=imaplib.IMAP4_SSL,
                 smtp_host=SMTP_HOST, imap_host=IMAP_HOST):
        self.sender = sender
        self.password = password
        self.digest_to = digest_to
        self.smtp_factory = smtp_factory
        self.imap_factory = imap_factory
        self.smtp_host = smtp_host
        self.imap_host = imap_host

    @classmethod
    def from_settings(cls, settings, password_runner=subprocess.run):
        sender = load_account()
        return cls(sender, read_password(sender, password_runner), settings["mail"]["digest_to"])

    def send(self, subject, body, in_reply_to=None):
        """Sends one plain-text email to digest_to. Returns its Message-ID."""
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = self.digest_to
        msg["Subject"] = subject
        message_id = email.utils.make_msgid(domain=self.sender.split("@", 1)[1])
        msg["Message-ID"] = message_id
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to
        msg.set_content(body)
        with self.smtp_factory(self.smtp_host, SMTP_PORT, timeout=60) as smtp:
            smtp.login(self.sender, self.password)
            smtp.send_message(msg)
        return message_id

    def fetch_replies(self, since_uid):
        """Messages from digest_to in the alerts inbox with a UID above since_uid, oldest first.
        Reads with BODY.PEEK so nothing is marked as read."""
        replies = []
        with self.imap_factory(self.imap_host, IMAP_PORT, timeout=60) as imap:
            imap.login(self.sender, self.password)
            imap.select("INBOX", readonly=True)
            _, data = imap.uid("SEARCH", None, "FROM", f'"{self.digest_to}"', "UID", f"{since_uid + 1}:*")
            uids = [int(u) for u in (data[0] or b"").split() if int(u) > since_uid]
            for uid in sorted(uids):
                _, parts = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
                raw = next(p[1] for p in parts if isinstance(p, tuple))
                replies.append(parse_reply(uid, raw, self.sender))
        return [r for r in replies if r["from"] == self.digest_to.lower()]

    def fetch_alerts(self, known_ids):
        """Job alert mail (Tech Jobs for Good and LinkedIn) in the INBOX and Spam folders whose Message-ID is
        not in known_ids, oldest first within each folder. Every alert is returned, whoever it is for: the
        reader decides whose run reads it. Reads with BODY.PEEK, so nothing is marked read or moved."""
        found = []
        with self.imap_factory(self.imap_host, IMAP_PORT, timeout=60) as imap:
            imap.login(self.sender, self.password)
            for folder in ALERT_FOLDERS:
                imap.select(f'"{folder}"', readonly=True)
                uids = set()
                for key, value in ALERT_SEARCHES:
                    _, data = imap.uid("SEARCH", None, key, value)
                    uids.update(int(u) for u in (data[0] or b"").split())
                for uid in sorted(uids):
                    _, parts = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
                    raw = next(p[1] for p in parts if isinstance(p, tuple))
                    item = parse_reply(uid, raw, self.sender)
                    if not item["alert"] or item["message_id"] in known_ids:
                        continue
                    item["folder"] = folder
                    found.append(item)
        return found


def tagged_recipient(sender, header_values):
    """The +tag address of the alerts inbox (sender+tag@domain) among these header values, lowercased;
    None when no recipient carries a tag. Mail sent there is an alert forwarded to a +tag address,
    not an answer to a digest, so the reply reader skips it."""
    local, _, domain = sender.lower().partition("@")
    for value in header_values:
        for _, addr in email.utils.getaddresses([value]):
            addr_local, _, addr_domain = addr.lower().partition("@")
            if addr_domain == domain and addr_local.startswith(local + "+"):
                return addr.lower()
    return None


TJFG_HOST = "techjobsforgood.com"
FORWARDED_TJFG_RE = re.compile(r"^>?\s*From:.*@techjobsforgood\.com", re.I | re.M)
LINKEDIN_ALERT_ADDRESS = "jobalerts-noreply@linkedin.com"  # the sender of LinkedIn's job alert emails
FORWARDED_LINKEDIN_RE = re.compile(r"^>?\s*From:.*jobalerts-noreply@linkedin\.com", re.I | re.M)
ALERT_FOLDERS = ("INBOX", "[Gmail]/Spam")  # a forward can land in Spam, and the reader must see it
ALERT_SEARCHES = (("FROM", f'"{TJFG_HOST}"'), ("SUBJECT", '"Tech Jobs for Good"'), ("BODY", f'"{TJFG_HOST}"'),
                  ("FROM", f'"{LINKEDIN_ALERT_ADDRESS}"'), ("BODY", f'"{LINKEDIN_ALERT_ADDRESS}"'))


def alert_kind(msg, text):
    """'tjfg' for Tech Jobs for Good mail, 'linkedin' for LinkedIn job alert mail, None for anything
    else. Each is recognised directly, through a sender header a forward keeps (Reply-To, Sender,
    Return-Path, X-Original-From), or inside a hand-forward, where the original sender's From line is
    quoted in the body."""
    headers = " ".join(header_text(msg, n) for n in ("From", "Reply-To", "Sender", "Return-Path", "X-Original-From"))
    headers = headers.lower()
    if TJFG_HOST in headers or FORWARDED_TJFG_RE.search(text or ""):
        return "tjfg"
    if LINKEDIN_ALERT_ADDRESS in headers or FORWARDED_LINKEDIN_RE.search(text or ""):
        return "linkedin"
    return None


def tag_of(address):
    """The +tag of an alerts-inbox address (sample.alerts+sam@example.test gives 'sam'), lowercased;
    None when there is no tag."""
    if not address:
        return None
    return address.partition("@")[0].partition("+")[2].lower() or None


def parse_reply(uid, raw, sender=""):
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    body = msg.get_body(preferencelist=("plain",))
    text = body.get_content() if body is not None else ""
    _, addr = email.utils.parseaddr(header_text(msg, "From"))
    addressed = [header_text(msg, n) for n in ("To", "Cc", "Delivered-To", "X-Original-To")]
    tagged = tagged_recipient(sender, addressed) if sender else None
    kind = alert_kind(msg, text)
    return {
        "uid": uid,
        "from": addr.lower(),
        "subject": header_text(msg, "Subject"),
        "message_id": header_text(msg, "Message-ID"),
        "in_reply_to": header_text(msg, "In-Reply-To"),
        "references": header_text(msg, "References"),
        "date": header_text(msg, "Date"),
        "text": text,
        "tagged_to": tagged,
        "alert_tag": tag_of(tagged),
        "alert": kind is not None,
        "alert_kind": kind,
    }
