#!/usr/bin/env python3
"""The 6:30 AM run as a macOS launch agent. You run it yourself:

    python3 finder/schedule.py print     # shows the launch agent file; changes nothing
    python3 finder/schedule.py install   # writes it to ~/Library/LaunchAgents and loads it
    python3 finder/schedule.py remove    # unloads it and deletes the file

launchd runs a calendar job missed during sleep when the Mac wakes, and coalesces the missed runs
into one. A Mac with its lid closed on battery may not wake for it; that is not yet verified.
"""

import os
import plistlib
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LABEL = "com.job-search-kit.jobfinder"
AGENT_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
LOG_PATH = os.path.expanduser("~/Library/Logs/job-search-kit-jobfinder.log")


def agent(root=ROOT, run_at=(6, 30)):
    return {
        "Label": LABEL,
        "ProgramArguments": ["/usr/bin/python3", os.path.join(root, "finder", "daily.py")],
        "WorkingDirectory": root,
        "StartCalendarInterval": {"Hour": run_at[0], "Minute": run_at[1]},
        "StandardOutPath": LOG_PATH,
        "StandardErrorPath": LOG_PATH,
        "EnvironmentVariables": {
            "PATH": os.path.expanduser("~/.local/bin") + ":/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
    }


def domain():
    return f"gui/{os.getuid()}"


def main(argv):
    action = argv[0] if argv else "print"
    if action == "print":
        sys.stdout.write(plistlib.dumps(agent()).decode("utf-8"))
        return 0
    if action == "install":
        os.makedirs(os.path.dirname(AGENT_PATH), exist_ok=True)
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(AGENT_PATH, "wb") as f:
            plistlib.dump(agent(), f)
        subprocess.run(["launchctl", "bootout", f"{domain()}/{LABEL}"], capture_output=True)
        proc = subprocess.run(["launchctl", "bootstrap", domain(), AGENT_PATH], capture_output=True, text=True)
        if proc.returncode != 0:
            print("launchctl could not load the job: " + proc.stderr.strip())
            return 1
        print(f"Installed. The job runs at 6:30 AM, or on the first wake after. Log: {LOG_PATH}")
        return 0
    if action == "remove":
        subprocess.run(["launchctl", "bootout", f"{domain()}/{LABEL}"], capture_output=True)
        if os.path.exists(AGENT_PATH):
            os.remove(AGENT_PATH)
        print("Removed.")
        return 0
    print("Usage: schedule.py print | install | remove")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
