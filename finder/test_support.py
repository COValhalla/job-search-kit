"""Shared helpers for the finder tests: real fixture postings, a sandbox for every state path,
and fakes for SMTP, IMAP and the mailbox. Not a test module itself.

The tests read one made-up person, the sample in fixtures/sample_person (Pat Example, who lives in
Oregon). Importing this module copies that sample into a temporary people/ folder and points the
finder at it, so no test reads or writes a real person's folder.
"""

import atexit
import contextlib
import email.message
import json
import os
import shutil
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import alerts as A  # noqa: E402
import finder as F  # noqa: E402
import picks as P  # noqa: E402

SAMPLE_SOURCE = os.path.join(HERE, "fixtures", "sample_person")
SAMPLE_PERSON = "pat"
SECOND_PERSON = "sam"  # the second made-up person, for the tests that need two folders


def _sample_people_dir():
    """A temporary people/ folder holding the two made-up people. Sam is Pat's settings with Sam's own
    name, digest address, alert tag, one more title and the alert skip. Nothing writes to the folder itself: each test
    sandbox writes its state into its own temporary folder."""
    root = tempfile.mkdtemp(prefix="sample-people-")
    atexit.register(shutil.rmtree, root, True)
    shutil.copytree(SAMPLE_SOURCE, os.path.join(root, SAMPLE_PERSON))
    sam = os.path.join(root, SECOND_PERSON)
    shutil.copytree(SAMPLE_SOURCE, sam)
    settings = F.load_json(os.path.join(sam, "settings.json"))
    settings["name"] = "Sam Example"
    settings["mail"] = dict(settings["mail"], digest_to="sam@example.test", alert_tag="sam")
    settings["rules"]["title_patterns"] = settings["rules"]["title_patterns"] + ["solutions? engineers?"]
    settings["rules"]["alert_title_level"] = "skip"  # Sam's LinkedIn alert already picks the titles
    with open(os.path.join(sam, "settings.json"), "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
    return root


F.PEOPLE_DIR = _sample_people_dir()
F.use_person(SAMPLE_PERSON)


def fixture(name):
    with open(os.path.join(HERE, "fixtures", name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def real_postings():
    """Every posting from the saved real API responses, parsed by the finder's own parsers."""
    jobs = []
    jobs += F.parse_lever(fixture("lever_ro"), {"slug": "ro", "name": "Ro"})
    jobs += F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})
    jobs += F.parse_greenhouse(fixture("greenhouse_bitwarden"), {"slug": "bitwarden", "name": "Bitwarden"})
    jobs += F.parse_remotive(fixture("remotive_software_dev"))
    jobs += F.parse_remoteok(fixture("remoteok"))
    jobs += F.parse_hn_comments(fixture("hn_hiring_comments")["comments"])
    return jobs


def shown_item(job, n, score=4):
    """A digest item for a real posting, built the way the finder builds one."""
    row = {"job": job, "scored": {"reason": "Fits the build side of the role.", "gaps": "none"},
           "score": score, "place_flags": ["Remote US"], "pay_flags": ["pay not listed"],
           "size_guess": "small", "product_direction": True}
    return F.shown_record(n, row)


def every_link_opens(url, timeout=20):
    """Stands in for finder.open_link in a sandboxed run, which opens no posting page: every link
    answers the way a live posting does, 200 at the same address."""
    return 200, url


@contextlib.contextmanager
def sandbox(tmp, person=SAMPLE_PERSON):
    """Points every state, output and job path into tmp, so a test never touches the person's own
    jobs/, state/ or out/. The person's settings and
    watch list are read from their folder (Pat by default); everything written goes to tmp.
    Inside the sandbox a run's use_person is replaced, so it cannot point the writes back into people/,
    and no posting link is opened (every_link_opens). Yields the sandboxed jobs folder."""
    jobs = os.path.join(tmp, "jobs")
    os.makedirs(jobs)
    state = os.path.join(tmp, "state")
    sample_dir = os.path.join(F.PEOPLE_DIR, person)
    with mock.patch.multiple(P, JOBS_DIR=jobs, PICKS_PATH=os.path.join(state, "picks.json"),
                             DIGESTS_PATH=os.path.join(state, "digests.json"),
                             REPLIES_PATH=os.path.join(state, "replies.json")), \
            mock.patch.object(F, "use_person", lambda name: None), \
            mock.patch.object(F, "open_link", every_link_opens), \
            mock.patch.object(A, "state_path", lambda: os.path.join(state, "alerts.json")), \
            mock.patch.multiple(F, PERSON=person, PERSON_DIR=sample_dir,
                                SETTINGS_PATH=os.path.join(sample_dir, "settings.json"),
                                WATCH_PATH=os.path.join(sample_dir, "watch_list.json"),
                                SEEN_PATH=os.path.join(state, "seen.json"),
                                OUT_DIR=os.path.join(tmp, "out"),
                                VERDICTS_PATH=os.path.join(state, "verdicts.json")):
        yield jobs


class FakeSMTP:
    """Stands in for smtplib.SMTP_SSL: records the login and the messages, sends nothing."""

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port
        self.logins, self.messages = [], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        self.logins.append((user, password))

    def send_message(self, msg):
        self.messages.append(msg)


class FakeIMAP:
    """Stands in for imaplib.IMAP4_SSL: UID SEARCH returns search_uids, FETCH returns raw[uid]."""

    def __init__(self, host, port, timeout=None, search_uids=(), raw=None):
        self.search_uids = list(search_uids)
        self.raw = raw or {}
        self.login_args = None
        self.selected = None
        self.fetched = []
        self.search_args = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        self.login_args = (user, password)

    def select(self, box, readonly=False):
        self.selected = (box, readonly)
        return "OK", [str(len(self.raw)).encode()]

    def uid(self, command, *args):
        if command == "SEARCH":
            self.search_args = args
            return "OK", [b" ".join(str(u).encode() for u in self.search_uids)]
        if command == "FETCH":
            uid = int(args[0])
            self.fetched.append(uid)
            data = self.raw[uid]
            return "OK", [(f"{uid} (UID {uid} BODY[] {{{len(data)}}}".encode(), data), b")"]
        raise AssertionError(f"unexpected IMAP command {command}")


def raw_reply(sender, to, subject, text, message_id, in_reply_to=None):
    """A real RFC 822 message as the alerts inbox would hold it."""
    msg = email.message.EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(text)
    return msg.as_bytes()


class FakeMailbox:
    """What daily.py needs from mail.Mailbox: it records sent digests and serves queued replies."""

    def __init__(self):
        self.sent = []
        self.replies = []

    def send(self, subject, body, in_reply_to=None):
        message_id = f"<digest-{len(self.sent) + 1}@test.invalid>"
        self.sent.append({"subject": subject, "body": body, "message_id": message_id,
                          "in_reply_to": in_reply_to})
        return message_id

    def fetch_replies(self, since_uid):
        return [r for r in self.replies if r["uid"] > since_uid]

    def fetch_alerts(self, known_ids):
        return []
