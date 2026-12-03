"""Tests for finder/mac_password.py: the native password dialog and the keychain save.

Intent: the setup steps take the Google app password and the Adzuna keys from a native macOS dialog,
never from a Terminal prompt or a command line (setup without Terminal). The dialog and security are
stood in here; no test opens a dialog or touches a keychain.

Run: python3 finder/test_mac_password.py
"""

import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import mac_password as M  # noqa: E402

STANDIN_SECRET = "standin-secret-0123"


class FakeRunner:
    """Records each call and answers the way osascript or security would."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        returncode, stdout = self.answers.pop(0)
        return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr="")


class AskPassword(unittest.TestCase):
    def test_the_typed_text_comes_back_without_its_newline(self):
        runner = FakeRunner([(0, STANDIN_SECRET + "\n")])
        self.assertEqual(M.ask_password("Type it.", runner=runner), STANDIN_SECRET)
        argv, _ = runner.calls[0]
        self.assertEqual(argv[:2], [M.OSASCRIPT, "-e"])
        self.assertIn("with hidden answer", argv[2])  # the dialog hides what is typed

    def test_a_cancelled_dialog_returns_none(self):
        runner = FakeRunner([(1, "")])
        self.assertIsNone(M.ask_password("Type it.", runner=runner))


class SavePassword(unittest.TestCase):
    def test_the_password_goes_to_security_on_stdin_and_never_in_its_arguments(self):
        runner = FakeRunner([(0, ""), (0, "")])
        self.assertTrue(M.save_password("job-search-kit job finder", "sample.alerts@example.test",
                                        STANDIN_SECRET, runner=runner))
        (argv, kwargs), (check_argv, _) = runner.calls
        self.assertEqual(argv, [M.SECURITY, "-i"])
        self.assertIn(f'-w "{STANDIN_SECRET}"', kwargs["input"])
        self.assertIn('-s "job-search-kit job finder"', kwargs["input"])
        self.assertNotIn(STANDIN_SECRET, " ".join(argv))
        self.assertNotIn(STANDIN_SECRET, " ".join(check_argv))

    def test_the_check_reads_whether_an_item_exists_and_not_its_value(self):
        runner = FakeRunner([(0, ""), (0, "")])
        M.save_password("svc", "acct", STANDIN_SECRET, runner=runner)
        check_argv = runner.calls[1][0]
        self.assertEqual(check_argv[:2], [M.SECURITY, "find-generic-password"])
        self.assertNotIn("-w", check_argv)

    def test_a_missing_item_after_the_save_is_reported_as_not_saved(self):
        runner = FakeRunner([(0, ""), (44, "")])
        self.assertFalse(M.save_password("svc", "acct", STANDIN_SECRET, runner=runner))


class Quoting(unittest.TestCase):
    def test_security_words_escape_backslashes_and_quotes(self):
        self.assertEqual(M.security_quote('a"b\\c'), '"a\\"b\\\\c"')

    def test_applescript_text_escapes_backslashes_and_quotes(self):
        self.assertEqual(M.applescript_string('say "hi" \\'), '"say \\"hi\\" \\\\"')


if __name__ == "__main__":
    unittest.main(verbosity=2)
