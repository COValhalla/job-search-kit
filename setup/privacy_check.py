#!/usr/bin/env python3
"""Checks the shared project before it is published, and says what it found. Run it from the project root:

    python3 setup/privacy_check.py                  # the generic checks
    python3 setup/privacy_check.py --terms FILE     # also the personal terms in FILE (one per line)

The generic checks read the files git tracks:
  - nothing tracked under people/ (a person's folder is never shared);
  - no email address outside the example domains and the job-board senders the finder reads;
  - the same checks on what a file hides: decoded mail parts, decoded header words and base64 runs;
  - people/ is ignored by git, so a friend's folder cannot be committed by accident;
  - the history has one commit that holds files (an empty commit with no files is allowed).

--terms reads a file the publisher keeps outside the project: the names and addresses that must never
appear in a tracked file. Its contents are never printed; a match prints only the file that holds it.

Exits 0 when everything passes, 1 when anything is found, 2 when it cannot run. Standard library only.
"""

import argparse
import base64
import binascii
import email
import os
import re
import subprocess
import sys
from email import policy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
# Example domains, the sender domains of the job boards the finder reads or quotes in its fixtures, and
# github.com, whose SSH links (git@github.com:owner/repo) read as addresses; no person's mailbox is there.
SAFE_DOMAINS = {"example.com", "example.org", "example.net", "example.test", "test.invalid", "mastodon.social",
                "linkedin.com", "techjobsforgood.com", "github.com"}
# Public contact addresses printed inside saved job postings and alert mail (the fixtures are real saved
# responses). They belong to the companies, not to a person, so each is listed exactly here.
ALLOWED_ADDRESSES = {
    "security@linear.app", "talent@ro.co", "talentacquisition@careaccess.com", "techjobs@fluencetraining.com",
}
BINARY_SUFFIXES = (".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".zip", ".gz")
# A run of base64 characters, possibly wrapped over several lines, as mail and JSON hold it.
BASE64_RUN_RE = re.compile(r"(?:[A-Za-z0-9+/]{40,}={0,2}\r?\n?)+")


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)


def address_outside_allowed(match):
    return match.group(1).lower() not in SAFE_DOMAINS and match.group(0).lower() not in ALLOWED_ADDRESSES


def scannable_views(text):
    """The text as it reads, then what it hides: each decoded mail part, each decoded header value and
    each base64 run decoded to text. Addresses and terms are looked for in every view, so an address
    encoded inside a mail part or a base64 block is found the same as a plain one."""
    views = [text]
    if "MIME-Version" in text or "Content-Transfer-Encoding" in text:
        message = email.message_from_string(text, policy=policy.default)
        for value in message.values():
            views.append(str(value))
        for part in message.walk():
            if part.is_multipart():
                continue
            payload = part.get_payload(decode=True) or b""
            views.append(payload.decode(part.get_content_charset() or "utf-8", "replace"))
    for run in BASE64_RUN_RE.findall(text):
        compact = "".join(run.split())
        try:
            views.append(base64.b64decode(compact + "=" * (-len(compact) % 4)).decode("utf-8", "replace"))
        except (binascii.Error, ValueError):
            continue
    return views


def tracked_files(root):
    out = git(root, "ls-files", "-z").stdout
    return [p for p in out.split("\0") if p]


def read_text(root, path):
    try:
        with open(os.path.join(root, path), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def load_terms(path):
    with open(path, encoding="utf-8") as f:
        return [ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")]


def check(root, terms=()):
    """Returns the list of problems found, each a plain sentence. An empty list means every check passed."""
    problems = []
    files = tracked_files(root)

    under_people = [p for p in files if p.startswith("people/")]
    if under_people:
        problems.append(f"{len(under_people)} tracked file(s) under people/, for example {under_people[0]}; "
                        "a person's folder must never be committed")

    ignored = git(root, "check-ignore", "-q", "people/anyone/settings.json")
    if ignored.returncode != 0:
        problems.append("people/ is not ignored by git, so a person's folder could be committed by accident")

    for path in files:
        if path.endswith(BINARY_SUFFIXES):
            continue
        text = read_text(root, path)
        if text is None:
            continue
        views = scannable_views(text)
        if any(address_outside_allowed(match) for view in views for match in EMAIL_RE.finditer(view)):
            problems.append(f"an email address outside the example domains in {path}")
        if any(term.lower() in view.lower() for term in terms for view in views) or \
                any(term.lower() in path.lower() for term in terms):
            problems.append(f"a personal term from the terms file is in {path}")

    commits_with_files = 0
    for sha in git(root, "rev-list", "HEAD").stdout.split():
        if git(root, "ls-tree", "-r", "--name-only", sha).stdout.strip():
            commits_with_files += 1
    if commits_with_files != 1:
        problems.append(f"the history has {commits_with_files} commits that hold files; it must have one")
    return problems


def main(argv, root=ROOT):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--terms", help="a file of personal terms kept outside the project")
    args = ap.parse_args(argv)
    if git(root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        print("This folder is not a git project, so it cannot be checked.", file=sys.stderr)
        return 2
    terms = []
    if args.terms:
        try:
            terms = load_terms(args.terms)
        except OSError:
            print("The terms file could not be read, so nothing was checked against it.", file=sys.stderr)
            return 2
    problems = check(root, terms)
    if problems:
        print("Privacy check failed:")
        for p in problems:
            print(f"- {p}")
        return 1
    scope = f"with {len(terms)} personal term(s)" if terms else "with the generic checks only"
    print(f"Privacy check passed {scope}: {len(tracked_files(root))} tracked files, one commit with files.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
