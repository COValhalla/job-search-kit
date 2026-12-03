#!/usr/bin/env python3
"""Daily run for the job finder, for every person in people/<name>/, one after another. For each
person, in order, by that person's digest_by setting in settings.json:

  email (the default): read the person's replies from the alerts inbox and apply them, run the finder,
    draft up to a few yes picks, and email the digest to the person's own address (mail.digest_to).
  app: run the finder and write the digest to out/digest-<date>.md. Nothing is emailed or read from
    mail. The person's picks are typed into the chat and applied with finder/picks.py, and the
    next run drafts their resumes.

A failed run emails an email-digest person one line saying what failed, and writes the same line to
an app-digest person's digest file when none is there yet. A failure for one person does not stop the
others.

Run from the project root:
    python3 finder/daily.py              # the real run; launchd runs this at 6:30 AM (see schedule.py)
    python3 finder/daily.py --no-send    # finder only: prints each digest; sends nothing, reads no
                                         # replies, drafts nothing and saves no picks
    python3 finder/daily.py --person <name>  # only that person's folder (default: every folder in people/)

Standard library only. Mail: finder/mail.py. Picks and drafts: finder/picks.py.
"""

import argparse
import datetime as dt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import alerts  # noqa: E402
import finder as F  # noqa: E402
import mail  # noqa: E402
import picks  # noqa: E402


def one_line(text):
    return " ".join(str(text).split())[:300]


def digest_email(who, day, result, reply_lines, draft_lines, status_lines, new_count):
    subject = f"Job digest {day} for {who}: {new_count} new"
    body = []
    if result["rc"] != 0:
        subject = f"Job digest {day} for {who}: part of the run failed"
        body += ["Part of this run failed: scoring did not finish for some jobs. They are retried on the next run.", ""]
    body.append(result["text"].rstrip())
    if reply_lines:
        body += ["", "Your replies in this run:"] + [f"- {ln}" for ln in reply_lines]
    if draft_lines:
        body += ["", "Resume drafts in this run (uncommitted, in jobs/, please review):"] + [f"- {ln}" for ln in draft_lines]
    if status_lines:
        body += ["", "Still open from earlier picks:"] + [f"- {ln}" for ln in status_lines]
    body += ["", "Reply to this email with picks, for example \"1 yes, 3 no too senior\".",
             "A yes saves the job and drafts a resume. A no with a reason helps the next scoring."]
    return subject, "\n".join(body) + "\n"


def read_alerts_safely(mailbox, day):
    """The job alert mail for this run (Tech Jobs for Good and LinkedIn). A failure is one line in the
    digest, never a failed run."""
    try:
        return alerts.read_new_alerts(mailbox, day)
    except Exception as exc:
        line = one_line(f"{type(exc).__name__}: {exc}")
        return {"jobs": [], "notes": [f"Job alerts were not read this run: {line}."],
                "pending": [], "watch": alerts.watch_for_run(), "path": None}


def digest_address(name):
    """The address a person's digest goes to and their replies come from, lowercased; None if the
    person's settings do not give one."""
    try:
        address = F.load_json(os.path.join(F.PEOPLE_DIR, name, "settings.json"))["mail"]["digest_to"]
    except Exception:  # a broken settings file is reported by that person's own run
        return None
    return str(address).strip().lower() or None


def people_to_run(name=None):
    """The people this run covers: the named one, or every folder in people/, in name order."""
    names = F.people()
    if name is not None:
        if name not in names:
            raise ValueError(f"there is no people/{name}/settings.json")
        return [name]
    if not names:
        raise ValueError("no folder in people/ holds a settings.json")
    return names


def shared_addresses(names):
    """Digest addresses that more than one person uses. Replies would be read by both of them, so
    no one with a shared address gets a digest until it is changed."""
    seen = {}
    for name in names:
        address = digest_address(name)
        if address:
            seen.setdefault(address, []).append(name)
    return {address for address, owners in seen.items() if len(owners) > 1}


DIGEST_MODES = ("email", "app")


def digest_mode(settings):
    """How this person gets the digest: "email" (as built, and the default when the setting is absent)
    or "app". Any other value stops that person's run with a line saying so."""
    mode = settings.get("digest_by", "email")
    if mode not in DIGEST_MODES:
        raise ValueError(f"digest_by in settings.json is {mode!r}; it must be email or app")
    return mode


def digest_path(day):
    return os.path.join(F.OUT_DIR, f"digest-{day}.md")


def settle_failed_app_digest(day, previous, line):
    """An app-digest person has no email to say what failed, so the digest file says it. The run writes
    the digest file before it knows whether any source answered, so a failed run puts back the digest
    file from earlier today when there was one, and otherwise writes the failure line."""
    os.makedirs(F.OUT_DIR, exist_ok=True)
    with open(digest_path(day), "w", encoding="utf-8") as f:
        if previous is not None:
            f.write(previous)
        else:
            f.write(f"# Job digest, {day}\n\nThe job finder did not run: {line}.\n")


def run_person_in_app(args, day, who, settings):
    """The app digest: the run writes out/digest-<day>.md and sends nothing. The picks typed into the
    chat are applied by picks.py; the drafts for them are made here, as in an email run."""
    state = picks.load_state()
    previous = None
    if os.path.exists(digest_path(day)):
        with open(digest_path(day), encoding="utf-8") as f:
            previous = f.read()
    try:
        result = F.run(day, persist=not args.no_send, alerts=None)
        if not result["stats"]["fetched"]:
            detail = "; ".join(result["errors"]) or "no postings came back"
            raise RuntimeError(f"no job source answered ({detail})")
        if args.no_send:
            print(result["text"], end="")
            return result["rc"]
        draft_lines = picks.draft_pending(state, settings["max_drafts_per_run"], day)
        picks.remember_digest(state, picks.app_digest_id(day), day, result["shown"])
        print(f"digest written for {who}: {result['digest_path']}")
        if draft_lines:
            print("drafts this run: " + "; ".join(draft_lines))
        return result["rc"]
    except Exception as exc:
        line = one_line(f"{type(exc).__name__}: {exc}")
        print(f"Job finder did not run on {day} for {who}: {line}", file=sys.stderr)
        if not args.no_send:
            settle_failed_app_digest(day, previous, line)
        return 1
    finally:
        if not args.no_send:
            picks.save_state(state)


def run_person(name, args, day, shared):
    """One person's daily run. Returns its exit code. A failure is printed, and emailed to this
    person when the mailbox is up, and never stops another person's run."""
    print(f"== {name}, digest date {day}")
    try:
        picks.start_person(name)
        settings = F.load_json(F.SETTINGS_PATH)
    except Exception as exc:
        print(f"Job finder did not run on {day} for {name}: {one_line(f'{type(exc).__name__}: {exc}')}", file=sys.stderr)
        return 1
    who = settings.get("name") or name
    try:
        mode = digest_mode(settings)
    except ValueError as exc:
        print(f"Job finder did not run on {day} for {who}: {exc}", file=sys.stderr)
        return 1
    if mode == "app":
        return run_person_in_app(args, day, who, settings)
    address = digest_address(name)
    if address is None:
        print(f"Job finder did not run on {day} for {who}: mail.digest_to in its settings.json is empty.", file=sys.stderr)
        return 1
    if address in shared:
        print(f"Job finder did not run on {day} for {who}: the digest address {address} is also used by another "
              f"person in people/. Give each person their own address in settings.json.", file=sys.stderr)
        return 1

    mailbox = None
    if not args.no_send:
        try:
            mailbox = mail.Mailbox.from_settings(settings)
        except mail.MailError as exc:
            print(f"Job finder did not run on {day} for {who}: {exc}", file=sys.stderr)
            return 1

    state = picks.load_state()
    reply_lines, draft_lines = [], []
    try:
        if mailbox is not None:
            reply_lines = picks.process_replies(mailbox, state, day)
        alert_run = None
        if mailbox is not None and alerts.enabled(settings):
            alert_run = read_alerts_safely(mailbox, day)
        result = F.run(day, persist=not args.no_send, alerts=alert_run)
        if not result["stats"]["fetched"]:
            detail = "; ".join(result["errors"]) or "no postings came back"
            raise RuntimeError(f"no job source answered ({detail})")
        if mailbox is not None:
            draft_lines = picks.draft_pending(state, settings["max_drafts_per_run"], day)
        subject, body = digest_email(who, day, result, reply_lines, draft_lines,
                                     picks.draft_status_lines(state), result["new"])
        if args.no_send:
            print(f"--- email subject: {subject}\n{body}", end="")
            return result["rc"]
        message_id = mailbox.send(subject, body)
        picks.remember_digest(state, message_id, day, result["shown"])
        if alert_run is not None and alert_run.get("path"):
            alerts.finish_alerts(alert_run)
        print(f"sent: {subject}")
        return result["rc"]
    except Exception as exc:
        line = one_line(f"{type(exc).__name__}: {exc}")
        print(f"Job finder did not run on {day} for {who}: {line}", file=sys.stderr)
        if mailbox is not None:
            try:
                mailbox.send(f"Job finder did not run on {day} for {who}",
                             f"Job finder did not run on {day} for {who}: {line}.\n")
            except Exception as mail_exc:  # the one line above is all that can be said without mail
                print(f"the failure email was not sent: {type(mail_exc).__name__}", file=sys.stderr)
        return 1
    finally:
        if not args.no_send:
            picks.save_state(state)  # replies read and picks made before a failure are kept


def run_person_safely(name, args, day, shared):
    """run_person, with any error it did not expect printed for this person only, so the others still run."""
    try:
        return run_person(name, args, day, shared)
    except Exception as exc:
        print(f"Job finder did not run on {day} for {name}: {one_line(f'{type(exc).__name__}: {exc}')}", file=sys.stderr)
        return 1


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", default=dt.date.today().isoformat(), help="digest date, YYYY-MM-DD (default: today)")
    ap.add_argument("--no-send", action="store_true", help="run the finder and print the email; send nothing, read no replies, draft and save no picks")
    ap.add_argument("--person", help="only this folder in people/ (default: every folder in people/, in turn)")
    args = ap.parse_args(argv)
    day = args.date
    try:
        names = people_to_run(args.person)
    except ValueError as exc:
        print(f"Job finder did not run on {day}: {exc}", file=sys.stderr)
        return 1
    shared = shared_addresses(F.people())
    return max(run_person_safely(name, args, day, shared) for name in names)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
