"""Tests for setup/privacy_check.py: the checks run before the shared project is published.

Intent: the publisher can prove the shared project holds no person's folder, no real address and no
personal term from the terms file, and has one commit with files. Each test builds a small git project
in a temporary folder; no test reads the real project's history or the publisher's terms file.

Run: python3 setup/test_privacy_check.py
"""

import base64
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import privacy_check as PC  # noqa: E402

IDENTITY = ["-c", "user.name=Test Author", "-c", "user.email=test@example.test"]
# Joined at run time so this file holds no address outside the example domains; the check reads its text.
OUTSIDE_ADDRESS = "someone@" + "gmail.com"


def git(root, *args):
    subprocess.run(["git", "-C", root, *IDENTITY, *args], check=True, capture_output=True)


def write(root, path, text):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


def new_project(files, ignore="people/\n"):
    """A temporary git project with one commit holding files (and a .gitignore that ignores people/)."""
    root = tempfile.mkdtemp(prefix="privacy-check-")
    git(root, "init", "-q", "-b", "main")
    write(root, ".gitignore", ignore)
    for path, text in files.items():
        write(root, path, text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "chore: first")
    return root


class CleanProject(unittest.TestCase):
    def setUp(self):
        self.root = new_project({"README.md": "A job finder for everyone. Write to sam@example.test.\n"})
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_a_project_with_no_personal_content_passes(self):
        self.assertEqual(PC.check(self.root), [])

    def test_a_personal_term_from_the_terms_file_is_found_by_content_and_by_path(self):
        write(self.root, "notes.md", "Written for Quinn Testerson.\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "docs: notes")
        problems = PC.check(self.root, terms=["quinn testerson"])
        self.assertTrue(any("personal term" in p and "notes.md" in p for p in problems), problems)

    def test_a_personal_term_in_a_file_name_is_found(self):
        write(self.root, "quinn-notes.md", "nothing here\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "docs: notes")
        problems = PC.check(self.root, terms=["quinn"])
        self.assertTrue(any("personal term" in p for p in problems), problems)


class EachGenericCheck(unittest.TestCase):
    def test_a_tracked_file_under_people_is_reported(self):
        root = new_project({"people/pat/settings.json": "{}\n"}, ignore="")
        self.addCleanup(shutil.rmtree, root, True)
        problems = PC.check(root)
        self.assertTrue(any("under people/" in p for p in problems), problems)

    def test_people_not_ignored_is_reported(self):
        root = new_project({"README.md": "hello\n"}, ignore="")
        self.addCleanup(shutil.rmtree, root, True)
        self.assertTrue(any("not ignored" in p for p in PC.check(root)))

    def test_an_address_outside_the_example_domains_is_reported(self):
        root = new_project({"README.md": f"Write to {OUTSIDE_ADDRESS}.\n"})
        self.addCleanup(shutil.rmtree, root, True)
        self.assertTrue(any("email address outside the example domains in README.md" in p
                            for p in PC.check(root)))

    def test_an_address_hidden_in_a_base64_mail_part_is_reported(self):
        # Intent: a saved mail fixture cannot carry a personal address base64-encoded and pass the check.
        body = base64.b64encode(f"To: {OUTSIDE_ADDRESS}\n\nForwarded alert text.\n".encode("utf-8")).decode("ascii")
        mail = ("From: Pat Example <pat@example.test>\nMIME-Version: 1.0\n"
                "Content-Type: text/plain; charset=utf-8\nContent-Transfer-Encoding: base64\n\n" + body + "\n")
        root = new_project({"finder/fixtures/alert.eml": mail})
        self.addCleanup(shutil.rmtree, root, True)
        self.assertTrue(any("email address outside the example domains in finder/fixtures/alert.eml" in p
                            for p in PC.check(root)), PC.check(root))

    def test_an_address_in_a_base64_block_of_an_ordinary_file_is_reported(self):
        block = base64.b64encode(f'{{"contact": "{OUTSIDE_ADDRESS}"}}'.encode("utf-8")).decode("ascii")
        root = new_project({"fixtures/saved.json": f'{{"payload": "{block}"}}\n'})
        self.addCleanup(shutil.rmtree, root, True)
        self.assertTrue(any("email address outside the example domains in fixtures/saved.json" in p
                            for p in PC.check(root)), PC.check(root))

    def test_a_convertkit_subscriber_address_is_no_longer_allowed(self):
        # Intent: a subscriber's tracking address is never an allowed public contact. Built at run time so
        # this test file does not hold the address itself.
        address = "d0u3xdle5nu0hkzkxo0tmhzzlp845alh33n2" + "@convertkit-" + "mail.com"
        root = new_project({"README.md": f"Alerts from {address}.\n"})
        self.addCleanup(shutil.rmtree, root, True)
        self.assertTrue(any("email address outside the example domains in README.md" in p for p in PC.check(root)))

    def test_a_job_board_sender_domain_is_allowed(self):
        root = new_project({"README.md": "Alerts from jobs@linkedin.com are read.\n"})
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(PC.check(root), [])

    def test_a_git_ssh_link_to_github_is_not_reported_as_an_address(self):
        # Intent: the README-form links a friend clones from are not personal addresses, in any form the update accepts.
        root = new_project({"setup/update.py": "ssh = 'git@github.com:COValhalla/job-search-kit.git'\n"})
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(PC.check(root), [])

    def test_a_public_contact_in_a_saved_posting_is_allowed(self):
        root = new_project({"README.md": "Questions go to security@linear.app.\n"})
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(PC.check(root), [])

    def test_two_commits_that_hold_files_are_reported(self):
        root = new_project({"README.md": "one\n"})
        self.addCleanup(shutil.rmtree, root, True)
        write(root, "README.md", "two\n")
        git(root, "commit", "-q", "-am", "docs: second")
        problems = PC.check(root)
        self.assertTrue(any("commits that hold files" in p and "has 2" in p for p in problems), problems)

    def test_an_empty_first_commit_does_not_count_as_a_second_commit_with_files(self):
        root = tempfile.mkdtemp(prefix="privacy-check-")
        self.addCleanup(shutil.rmtree, root, True)
        git(root, "init", "-q", "-b", "main")
        git(root, "commit", "-q", "--allow-empty", "-m", "chore: initialize")
        write(root, ".gitignore", "people/\n")
        write(root, "README.md", "hello\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "feat: the project")
        self.assertEqual(PC.check(root), [])


class MainExitCodes(unittest.TestCase):
    def test_a_clean_project_exits_zero_and_says_so(self):
        root = new_project({"README.md": "hello\n"})
        self.addCleanup(shutil.rmtree, root, True)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(PC.main([], root=root), 0)
        self.assertIn("Privacy check passed", out.getvalue())

    def test_a_found_problem_exits_one_and_prints_the_list(self):
        root = new_project({"README.md": f"{OUTSIDE_ADDRESS}\n"})
        self.addCleanup(shutil.rmtree, root, True)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(PC.main([], root=root), 1)
        self.assertIn("Privacy check failed", out.getvalue())

    def test_a_folder_that_is_not_a_project_exits_two(self):
        root = tempfile.mkdtemp(prefix="privacy-check-")
        self.addCleanup(shutil.rmtree, root, True)
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(PC.main([], root=root), 2)

    def test_an_unreadable_terms_file_exits_two_and_names_no_term(self):
        root = new_project({"README.md": "hello\n"})
        self.addCleanup(shutil.rmtree, root, True)
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(PC.main(["--terms", os.path.join(root, "missing.txt")], root=root), 2)
        self.assertIn("could not be read", err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
