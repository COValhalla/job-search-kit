#!/usr/bin/env python3
"""Sets up the job alerts inbox for the daily finder: the alerts Gmail address and its app password.
Claude runs it with the address the person typed in the chat:

    python3 finder/setup_mail.py --address name@example.com

(Run with no --address, it asks for the address in the Terminal instead.) Then a native macOS dialog
asks for the Google app password. The password is typed into that dialog, saved straight to the login
keychain, and never in this script, a command line, a file in the project or a log. Then the script
checks that the inbox answers over IMAP. It sends nothing. Only the alerts inbox needs this: a
digest that is read in the app (digest_by "app") does not.
"""

import argparse
import imaplib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import mac_password  # noqa: E402
import mail  # noqa: E402


def main(argv=None, password_runner=subprocess.run, imap_factory=imaplib.IMAP4_SSL):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--address", help="the alerts Gmail address; asked for in the Terminal when left out")
    args = ap.parse_args(argv)
    address = (args.address if args.address is not None
               else input("Alerts inbox address (the new Gmail, for example name@example.com): ")).strip().lower()
    if "@" not in address or " " in address:
        print("That does not look like an email address. Nothing was changed.")
        return 1

    password = mac_password.ask_password(
        f"Type the Google app password for {address}. It is saved in the Mac keychain, not in a file or the chat.")
    if not password:
        print("No password was typed, so nothing was saved. Run this again.")
        return 1
    if not mac_password.save_password(mail.KEYCHAIN_SERVICE, address, password):
        print("The password was not saved to the keychain. Run this again.")
        return 1

    os.makedirs(os.path.join(HERE, "state"), exist_ok=True)
    with open(mail.ACCOUNT_PATH, "w", encoding="utf-8") as f:
        json.dump({"sender": address}, f, indent=1)

    # The check needs only the address and its password. The person's settings are copied in a later
    # step of the playbook, so they are not read here.
    try:
        box = mail.Mailbox(address, mail.read_password(address, password_runner), digest_to=None,
                           imap_factory=imap_factory)
        with box.imap_factory(box.imap_host, mail.IMAP_PORT, timeout=60) as imap:
            imap.login(box.sender, box.password)
            _, data = imap.select("INBOX", readonly=True)
            count = data[0].decode() if data and data[0] else "0"
    except mail.MailError as exc:
        print(f"Setup did not finish: {exc}. Nothing was sent.")
        return 1
    except imaplib.IMAP4.error:
        print(f"Gmail refused the sign-in for {address}. The app password is wrong, or it was made while "
              "signed into another Google account. Create a new app password for the alerts account, then "
              "run python3 finder/setup_mail.py again. That run replaces the saved address and password. "
              "Nothing was sent.")
        return 1
    print(f"Saved. The alerts inbox answered over IMAP: {count} messages in INBOX. Nothing was sent.")
    print("Next: python3 finder/schedule.py install")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
