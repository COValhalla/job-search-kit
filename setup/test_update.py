"""Tests for setup/update.py: a copy takes the shared project's latest version and leaves people/ alone.

Intent: a friend's copy updates with one command, the shared files match the shared project afterwards,
and the friend's folder under people/ is byte-for-byte unchanged. A copy whose shared files were edited by
hand is not changed at all. Each test builds a shared project and a copy in temporary folders, with a
local git remote; no test reaches the network.

Run: python3 setup/test_update.py
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import update as U  # noqa: E402

IDENTITY = ["-c", "user.name=Test Author", "-c", "user.email=test@example.test"]


def git(root, *args):
    return subprocess.run(["git", "-C", root, *IDENTITY, *args], check=True, capture_output=True, text=True)


def write(root, path, text):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


class UpdateCopy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="update-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.shared = os.path.join(self.tmp, "shared")
        os.makedirs(self.shared)
        git(self.shared, "init", "-q", "-b", "main")
        write(self.shared, ".gitignore", "people/\n")
        write(self.shared, "README.md", "version one\n")
        git(self.shared, "add", "-A")
        git(self.shared, "commit", "-q", "-m", "feat: version one")

        self.copy = os.path.join(self.tmp, "copy")
        git(self.tmp, "clone", "-q", self.shared, self.copy)
        write(self.copy, "people/pat/settings.json", '{"name": "Pat Example"}\n')
        write(self.copy, "people/pat/state/verdicts.json", "[]\n")
        root = mock.patch.object(U, "ROOT", self.copy)
        root.start()
        self.addCleanup(root.stop)

    def publish(self, text):
        write(self.shared, "README.md", text)
        git(self.shared, "commit", "-q", "-am", f"feat: {text.strip()}")

    def run_update(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = U.main(shared=self.shared)
        return code, out.getvalue()

    def test_a_copy_takes_the_latest_shared_version_and_people_is_byte_for_byte_unchanged(self):
        before = U.fingerprint("people")
        self.assertTrue(before)
        self.publish("version two\n")

        code, out = self.run_update()

        self.assertEqual(code, 0, out)
        with open(os.path.join(self.copy, "README.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "version two\n")
        self.assertEqual(U.fingerprint("people"), before)
        self.assertIn("Your folder under people/ is unchanged.", out)
        self.assertIn("feat: version two", out)

    def test_a_copy_already_up_to_date_is_reported_as_unchanged_and_exits_zero(self):
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assertIn("Your folder under people/ is unchanged.", out)

    def test_a_shared_file_edited_by_hand_is_not_changed_and_nothing_is_lost(self):
        self.publish("version two\n")
        write(self.copy, "README.md", "my own edit\n")
        before = U.fingerprint("people")

        code, out = self.run_update()

        self.assertEqual(code, 1)
        self.assertIn("Nothing was changed", out)
        with open(os.path.join(self.copy, "README.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "my own edit\n")
        self.assertEqual(U.fingerprint("people"), before)

    def test_a_copy_with_no_link_to_the_shared_project_says_so_and_changes_nothing(self):
        git(self.copy, "remote", "remove", "origin")
        code, out = self.run_update()
        self.assertEqual(code, 1)
        self.assertIn("no link to the shared project", out)

    def test_a_copy_made_from_a_template_is_refused_and_never_reports_an_update(self):
        # Intent: a copy whose origin is the friend's own repository (GitHub's "Use this template") must not
        # fetch itself and report an update; it is refused, and nothing in the copy changes.
        friend_repo = os.path.join(self.tmp, "friend-own-repo")
        os.makedirs(friend_repo)
        git(friend_repo, "init", "-q", "-b", "main")
        write(friend_repo, "README.md", "friend's own start\n")
        git(friend_repo, "add", "-A")
        git(friend_repo, "commit", "-q", "-m", "chore: from template")
        git(self.copy, "remote", "set-url", "origin", friend_repo)
        self.publish("version two\n")
        before = U.fingerprint("people")

        code, out = self.run_update()

        self.assertEqual(code, 1, out)
        self.assertIn("linked to a different repository", out)
        self.assertNotIn("Updated to", out)
        with open(os.path.join(self.copy, "README.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "version one\n")
        self.assertEqual(U.fingerprint("people"), before)

    def test_a_copy_with_its_own_commits_says_so_and_changes_nothing(self):
        write(self.copy, "NOTES.md", "my own notes\n")
        git(self.copy, "add", "NOTES.md")
        git(self.copy, "commit", "-q", "-m", "docs: my notes")
        self.publish("version two\n")
        code, out = self.run_update()
        self.assertEqual(code, 1)
        self.assertIn("commits the shared project does not have", out)
        self.assertNotIn("changed by hand", out)

    def test_the_link_a_friend_is_given_and_its_clone_forms_name_the_shared_project(self):
        # Intent: the README and GUIDE give the link without ".git"; a clone made as typed, or over SSH, or with a
        # trailing slash, is the shared project and must update.
        for origin in ["https://github.com/COValhalla/job-search-kit",
                       "https://github.com/COValhalla/job-search-kit.git",
                       "https://github.com/covalhalla/job-search-kit/",
                       "git@github.com:COValhalla/job-search-kit.git",
                       "ssh://git@github.com/COValhalla/job-search-kit"]:
            with self.subTest(origin=origin):
                self.assertTrue(U.same_project(origin, U.SHARED_PROJECT))

    def test_another_repository_is_not_the_shared_project(self):
        for origin in ["https://github.com/COValhalla/job-search-kit-fork",
                       "https://github.com/someone/job-search-kit.git",
                       "https://github.com/COValhalla/resume-builder.git"]:
            with self.subTest(origin=origin):
                self.assertFalse(U.same_project(origin, U.SHARED_PROJECT))

    def test_a_copy_whose_origin_differs_only_in_form_is_updated(self):
        git(self.copy, "remote", "set-url", "origin", self.shared + "/")
        self.publish("version two\n")

        code, out = self.run_update()

        self.assertEqual(code, 0, out)
        with open(os.path.join(self.copy, "README.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "version two\n")

    def test_people_tracked_by_git_in_a_copy_stops_the_update(self):
        git(self.copy, "add", "-f", "people/pat/settings.json")
        git(self.copy, "commit", "-q", "-m", "chore: wrong")
        self.publish("version two\n")
        code, out = self.run_update()
        self.assertEqual(code, 1)
        self.assertIn("tracked by git", out)
        with open(os.path.join(self.copy, "README.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "version one\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
