#!/usr/bin/env python3
"""Saves Adzuna's app ID and key for the daily finder in the macOS keychain. Claude runs it:

    python3 finder/setup_adzuna.py

A native macOS dialog asks for the app ID, then for the app key, and each is typed there, never in
the chat. The values are never in this script, a command line, a file in the project or a log. Then
the script makes one search to check that Adzuna accepts them. That search uses one call of the
allowance and sends nothing. Running this again replaces the saved values.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
import mac_password  # noqa: E402


def main():
    for account, label in ((F.ADZUNA_ID_ACCOUNT, "app ID"), (F.ADZUNA_KEY_ACCOUNT, "app key")):
        value = mac_password.ask_password(f"Type the Adzuna {label}. It is saved in the Mac keychain, not in a file or the chat.")
        if not value:
            print(f"No Adzuna {label} was typed, so nothing was saved. Run this again.")
            return 1
        if not mac_password.save_password(F.ADZUNA_SERVICE, account, value):
            print(f"The Adzuna {label} was not saved to the keychain. Run this again.")
            return 1

    try:
        found = len(F.fetch_adzuna({"country": "us", "queries": ["python engineer"], "results_per_page": 1}))
    except F.AdzunaError as exc:
        print(f"Setup did not finish: {exc}. The values are saved; run this again to replace them. Nothing was sent.")
        return 1
    print(f"Saved. Adzuna answered the test search: {found} posting(s) returned. Nothing was sent.")
    print("The next daily run reads Adzuna as well.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
