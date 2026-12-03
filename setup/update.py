#!/usr/bin/env python3
"""Brings this copy up to date with the shared project, and nothing else. Claude runs it when the
person says "update my system":

    python3 setup/update.py

It fetches the origin remote and fast-forwards this copy to its main branch. The origin must be the
shared project itself: a copy made with GitHub's "Use this template" button has its own repository as
origin, and it is refused, because it would fetch its own history and never receive the shared updates.
Only the shared files change: people/ is never tracked by git in a copy (see .gitignore), so a
fast-forward cannot reach it. As a check, this script records a fingerprint of every file under people/
before the update and compares it afterwards; if anything there changed, it says so and exits 1.

If the person edited a shared file in their copy, git refuses to fast-forward; the script says so and
changes nothing. Standard library only, and it needs git.
"""

import hashlib
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PEOPLE = "people"
REMOTE = "origin"
BRANCH = "main"
# The shared project every copy is made from.
SHARED_PROJECT = "https://github.com/COValhalla/job-search-kit.git"


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True)


def normalize(address):
    """One form for the same repository: the link with or without ".git" or a trailing "/", over HTTPS or SSH,
    in any letter case, compares equal. A password or token in the address is dropped with its user part."""
    text = address.strip().lower().rstrip("/")
    text = re.sub(r"^(?:https?://|ssh://)", "", text)
    text = re.sub(r"^[^/]*@", "", text)
    text = re.sub(r"^([^/]+):", r"\1/", text)
    if text.endswith(".git"):
        text = text[:-len(".git")]
    return text.rstrip("/")


def same_project(address, shared):
    return normalize(address) == normalize(shared)


def fingerprint(folder):
    """A digest of every file under folder, by relative path: equal digests mean byte-for-byte equal."""
    digests = {}
    base = os.path.join(ROOT, folder)
    if not os.path.isdir(base):
        return digests
    for dirpath, _, names in os.walk(base):
        for name in names:
            path = os.path.join(dirpath, name)
            with open(path, "rb") as f:
                digests[os.path.relpath(path, ROOT)] = hashlib.sha256(f.read()).hexdigest()
    return digests


def main(shared=SHARED_PROJECT):
    if not git("rev-parse", "--is-inside-work-tree").stdout.strip():
        print("This folder is not a copy of the shared project, so there is nothing to update.")
        return 1
    origin = git("remote", "get-url", REMOTE)
    if origin.returncode != 0:
        print("This copy has no link to the shared project (its origin remote is missing). Nothing was changed.")
        return 1
    if not same_project(origin.stdout, shared):
        print("This copy is linked to a different repository, not the shared project, so it cannot be updated "
              "from it. Nothing was changed. Make a new copy from the shared project's link.")
        return 1
    if git("ls-files", "--", PEOPLE).stdout.strip():
        print("Files under people/ are tracked by git in this copy, which should not happen. Nothing was changed.")
        return 1

    before = fingerprint(PEOPLE)
    fetched = git("fetch", REMOTE, BRANCH)
    if fetched.returncode != 0:
        print("The shared project could not be reached, so nothing was changed. Try again when the "
              "computer is online.")
        return 1
    merged = git("merge", "--ff-only", f"{REMOTE}/{BRANCH}")
    if merged.returncode != 0:
        # A fast-forward needs this copy's own commits to be part of the shared project's history.
        if git("merge-base", "--is-ancestor", "HEAD", f"{REMOTE}/{BRANCH}").returncode != 0:
            print("This copy has commits the shared project does not have, so it cannot be updated "
                  "automatically. Nothing was changed. Tell the person who shared the project.")
        else:
            print("The shared files in this copy were changed by hand, so they cannot be updated automatically. "
                  "Nothing was changed. Tell the person who shared the project.")
        return 1

    if fingerprint(PEOPLE) != before:
        print("The update changed files under people/. That should not happen; check the copy before using it.")
        return 1
    summary = git("log", "--oneline", "-1").stdout.strip()
    print(f"Updated to the shared project's latest version ({summary}). Your folder under people/ is unchanged.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
