"""A password typed into a native macOS dialog, saved to the login keychain. Used by the setup scripts
instead of a Terminal prompt, so a friend never needs Terminal.

    ask_password(prompt)            -> the text typed, or None when the dialog is cancelled
    save_password(service, account, password) -> True when the keychain holds the value afterwards

The password never goes on a command line: the dialog's output is read from a pipe, and the keychain
write is sent to `security -i` on its standard input. Both calls take a runner so tests can stand in
for osascript and security; no test writes to a real keychain.
"""

import subprocess

OSASCRIPT = "/usr/bin/osascript"
SECURITY = "/usr/bin/security"
DIALOG_TITLE = "Job search kit"


def applescript_string(text):
    """A double-quoted AppleScript string literal for text this project writes itself."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ask_password(prompt, runner=subprocess.run):
    """Shows a native dialog with a hidden field. Returns the text, or None if the person cancels."""
    script = (f'display dialog {applescript_string(prompt)} default answer "" with hidden answer '
              f'with title {applescript_string(DIALOG_TITLE)} buttons {{"Cancel", "Save"}} '
              f'default button "Save"\n'
              f'return text returned of result')
    proc = runner([OSASCRIPT, "-e", script], capture_output=True, text=True)
    if proc.returncode != 0:
        return None  # -128 is Cancel; any other failure also means nothing was typed
    return proc.stdout.rstrip("\n")


def security_quote(value):
    """A double-quoted word for security's own command parser."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_password(service, account, password, runner=subprocess.run):
    """Stores the password in the login keychain under service and account, replacing any saved value.
    Returns True when a keychain item for service and account exists afterwards. The check reads the
    item's existence only, never its value."""
    command = (f"add-generic-password -U -s {security_quote(service)} -a {security_quote(account)} "
               f"-w {security_quote(password)}\n")
    runner([SECURITY, "-i"], input=command, capture_output=True, text=True)
    check = runner([SECURITY, "find-generic-password", "-s", service, "-a", account],
                   capture_output=True, text=True)
    return check.returncode == 0
