"""Job alert mail: the alert reader and the employer boards (Tech Jobs for Good and LinkedIn alerts, and
routing by +tag).

Alert mail reaches the shared alerts inbox by a hand-forward or an automatic forward. Two kinds are read:
Tech Jobs for Good (sources.tech_jobs_for_good) and LinkedIn job alerts (sources.linkedin_alerts). Each
person's settings say which kinds they read. Routing decides whose run reads a message: mail sent to a
person's +tag (mail.alert_tag) is read only in that person's run; untagged mail that a person's digest
address forwarded by hand is read only in that person's run; any other untagged mail is read by everyone
who turned its kind on.

An alert job's employer is looked up once on the public Greenhouse, Lever and Ashby job lists: one request
per platform, at most three, stopping at the first board found. An employer is recorded after its check,
so it is never asked again. A board found is followed from then on, in people/<name>/state/alerts.json,
so it keeps working after the paid month ends. The alert's job is replaced by the board's posting with
the same title; when there is none, the alert's own line is scored and marked. Only public board
addresses are requested, never an alert site's address: a Tech Jobs for Good link is decoded locally to
its job page, and a LinkedIn job page is only linked, never requested. Standard library only.
"""

import base64
import collections
import datetime as dt
import email.utils
import os
import re
import urllib.error
import urllib.parse

import finder as F

BOARD_KINDS = ("greenhouse", "lever", "ashby")
CORPORATE_WORDS = {"inc", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "gmbh", "plc"}
TJFG_HOST = "techjobsforgood.com"
TJFG_SOURCE = "tjfg-alert"
LINKEDIN_SOURCE = "linkedin-alert"
SEEN_KEEP = 500
PARSERS = {"greenhouse": F.parse_greenhouse, "lever": F.parse_lever, "ashby": F.parse_ashby}
# One entry per kind of alert mail: the settings flag that turns it on, the job source and the words used
# in the digest notes.
KINDS = {
    "tjfg": {"setting": "tech_jobs_for_good", "source": TJFG_SOURCE, "notes": "Tech Jobs for Good alerts"},
    "linkedin": {"setting": "linkedin_alerts", "source": LINKEDIN_SOURCE, "notes": "LinkedIn alerts"},
}


def enabled(settings):
    """True when the person's settings turn on any kind of alert mail (sources.tech_jobs_for_good or
    sources.linkedin_alerts)."""
    sources = settings.get("sources", {})
    return any(sources.get(k["setting"]) for k in KINDS.values())


def person_entry(name, settings):
    """What routing needs to know about one person: the digest address their replies come from, their
    +tag and the alert kinds their settings turn on."""
    mail_cfg = settings.get("mail", {})
    return {"name": name,
            "digest_to": str(mail_cfg.get("digest_to", "")).strip().lower() or None,
            "alert_tag": str(mail_cfg.get("alert_tag", "")).strip().lower() or None,
            "sources": settings.get("sources", {})}


def everyone_entries():
    """A routing entry for every folder in people/. A folder whose settings do not load is left out, and
    its own run reports that."""
    out = []
    for name in F.people():
        try:
            out.append(person_entry(name, F.load_json(os.path.join(F.PEOPLE_DIR, name, "settings.json"))))
        except Exception:
            continue
    return out


def wanted_by(msg, me, everyone):
    """True when this person's run is the one that reads the message, by routing alone (the caller also
    checks the person's settings for its kind). A +tag that belongs to someone sends it to that person.
    Otherwise a message from a person's digest address (a hand-forward) goes to that person. Anything
    else is wanted by everyone, so the first person whose settings turn its kind on reads it."""
    tag = msg.get("alert_tag")
    for person in everyone:
        if tag and person["alert_tag"] == tag:
            return person["name"] == me["name"]
    for person in everyone:
        if person["digest_to"] and person["digest_to"] == msg.get("from"):
            return person["name"] == me["name"]
    return True


def reads(msg, me, everyone):
    """True when this person's run reads the alert message: routing says so and the person's settings
    turn on its kind."""
    kind = KINDS.get(msg.get("alert_kind"))
    if not kind or not me["sources"].get(kind["setting"]):
        return False
    return wanted_by(msg, me, everyone)


def employer_slug(name):
    """The board slug an employer name would have: lowercase letters and digits, without a leading
    'The' or a trailing company word ('Linear, Inc.' gives 'linear'). '' when nothing is left."""
    words = re.findall(r"[a-z0-9]+", str(name or "").lower())
    if words and words[0] == "the":
        words = words[1:]
    while words and words[-1] in CORPORATE_WORDS:
        words.pop()
    return "".join(words)


def find_board(name, fetch=None):
    """Looks for the employer's public board. Asks each platform once with the same slug, in
    BOARD_KINDS order, and stops at the first board found: at most three requests.

    Returns (board, status). status is "found" (board is {"kind", "slug", "name"}), "none" (no
    platform has the slug: a 404 each time) or "unknown" (a request failed other than with a 404 and
    no board was found; the caller must not record it, so the next run asks again)."""
    slug = employer_slug(name)
    if not slug:
        return None, "none"
    fetch = fetch or F.get_json
    unknown = False
    for kind in BOARD_KINDS:
        try:
            fetch(F.board_url(kind, slug))
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                unknown = True
            continue
        except Exception:  # a network or decoding failure: unknown, not a missing board
            unknown = True
            continue
        return {"kind": kind, "slug": slug, "name": name}, "found"
    return None, ("unknown" if unknown else "none")


def state_path():
    return os.path.join(F.PERSON_DIR, "state", "alerts.json")


def load_state(path=None):
    path = path or state_path()
    if not os.path.exists(path):
        return {"employers": {}, "followed": [], "seen_ids": []}
    state = F.load_json(path)
    state.setdefault("seen_ids", [])
    return state


def save_state(state, path=None):
    F.save_json(path or state_path(), state)


def needs_check(state, name):
    """True when the employer has a usable name and has not been checked before."""
    slug = employer_slug(name)
    return bool(slug) and slug not in state["employers"]


def record_check(state, name, board, day):
    """Records that the employer was checked on day. board is None when it has no public board."""
    state["employers"][employer_slug(name)] = {"name": name, "checked": day, "board": board}


def follow(state, board, day):
    """Adds a found board to the followed list. Returns True when it was not followed before."""
    if any(b["kind"] == board["kind"] and b["slug"] == board["slug"] for b in state["followed"]):
        return False
    state["followed"].append({**board, "added": day, "announced": False})
    return True


def with_followed(watch, state):
    """The watch list's boards plus the followed ones, without a board listed twice."""
    merged = {kind: list(watch.get(kind, [])) for kind in BOARD_KINDS}
    for board in state["followed"]:
        listed = merged.setdefault(board["kind"], [])
        if not any(b["slug"] == board["slug"] for b in listed):
            listed.append({"slug": board["slug"], "name": board["name"]})
    return merged


def watch_for_run(path=None):
    """The watch list with the followed boards, for a run that could not read the alerts: the boards
    followed earlier are still read that day."""
    return with_followed(F.load_json(F.WATCH_PATH), load_state(path))


# ---------------------------------------------------------------- reading an alert email

JOB_LINE_RE = re.compile(r"^-\s*\[(?P<head>[^\]]+)\]\((?P<link>[^)]+)\)(?:\s+-\s+(?P<pay>\$.*))?$")
# The date of the forwarded alert: Tech Jobs for Good writes "Date: On Thursday, October 29th, 2026 ...",
# a Gmail forward writes "Date: Sat, Oct 31, 2026 at 2:45 PM".
SENT_RE = re.compile(r"^Date: (?:On )?\w+, (\w+) (\d{1,2})\w*, (\d{4})", re.M)
LINKEDIN_TITLE_LINK_RE = re.compile(r"^<https://www\.linkedin\.com/comm/jobs/view/(\d+)/")
ZERO_WIDTH_RE = re.compile("[​͏]")


def decode_link(link):
    """A Tech Jobs for Good job link is a click-tracking address that carries the job page, base64 in
    its last part. The job page is returned; any other link is returned unchanged. Nothing is requested."""
    if not (urllib.parse.urlsplit(link).hostname or "").endswith("convertkit-mail.com"):
        return link
    token = link.rstrip("/").rsplit("/", 1)[-1]
    try:
        target = base64.b64decode(token + "=" * (-len(token) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return link
    return target if urllib.parse.urlsplit(target).hostname == TJFG_HOST else link


def sent_on(text, header_date):
    """The day the alert was sent: the date in the forwarded block, else the message's Date header."""
    m = SENT_RE.search(text or "")
    if m:
        for fmt in ("%B %d %Y", "%b %d %Y"):  # "October" or "Oct"
            try:
                return dt.datetime.strptime(" ".join(m.groups()), fmt).date().isoformat()
            except ValueError:
                pass
    try:
        return email.utils.parsedate_to_datetime(header_date).date().isoformat()
    except (TypeError, ValueError):
        return ""


def alert_jobs(text, sent=""):
    """The jobs in one Tech Jobs for Good alert's text. Each job line reads
    '- [Title - Company · Location](job link) - $low - $high', quoted with '> ' after a hand-forward.
    A job's text is its own line, which is what the scorer reads when no employer board is found."""
    jobs = []
    for raw in (text or "").splitlines():
        line = raw.replace("​", "").strip().lstrip(">").strip()
        m = JOB_LINE_RE.match(line)
        if not m:
            continue
        head, _, location = m.group("head").partition(" · ")
        title, dash, company = head.rpartition(" - ")
        if not dash or not title.strip() or not company.strip():
            continue
        url = decode_link(m.group("link").strip())
        ident = re.search(r"/jobs/(\d+)", url)
        jobs.append(F.make_job(TJFG_SOURCE, company, ident.group(1) if ident else url, title, url,
                               location, "", line, sent, m.group("pay") or ""))
    return jobs


def linkedin_jobs(text, sent=""):
    """The jobs in one LinkedIn job alert's text (plain text, as a forward carries it). Each job is a block:
    its title, a link to its job page, a blank line, then 'Company · Location'. The job's link is cleaned to
    linkedin.com/jobs/view/<id>/, without the tracking part. A job's text is its title and company line,
    which is what the scorer reads when no employer board is found. LinkedIn gives no pay."""
    lines = [ZERO_WIDTH_RE.sub("", raw).strip().lstrip(">").strip() for raw in (text or "").splitlines()]
    jobs, i = [], 0
    while i + 3 < len(lines):
        link = LINKEDIN_TITLE_LINK_RE.match(lines[i + 1])
        title = lines[i]
        if link and title and not title.startswith(("[image", "<")) and lines[i + 2] == "" and " · " in lines[i + 3]:
            company, _, location = lines[i + 3].partition(" · ")
            if company.strip():
                job_id = link.group(1)
                title = title.rstrip(".").strip()
                jobs.append(F.make_job(LINKEDIN_SOURCE, company, job_id, title,
                                       f"https://www.linkedin.com/jobs/view/{job_id}/", location, "",
                                       f"{title} - {lines[i + 3]}", sent, ""))
                i += 4
                continue
        i += 1
    return jobs


def jobs_of(kind, text, sent):
    """The jobs of one alert mail, read the way its kind is laid out."""
    if kind == "linkedin":
        return linkedin_jobs(text, sent)
    return alert_jobs(text, sent)


def title_key(title):
    return re.sub(r"[^a-z0-9]", "", str(title).lower())


def board_postings(board, fetch):
    """The board's public postings, through the same parser the watch list uses."""
    return PARSERS[board["kind"]](fetch(F.board_url(board["kind"], board["slug"])), board)


def read_new_alerts(mailbox, day, fetch=None, path=None, me=None, everyone=None):
    """Reads the alert mail this person's run is to read, and not yet read, and returns what the run needs:
    the alert jobs (a board's posting when the employer's board has one with the same title), the digest
    notes, the merged watch list and the message IDs to mark done. me and everyone are the routing entries
    (person_entry); by default they are this run's person and every folder in people/. Nothing is marked
    done here: finish_alerts does that once the digest is sent, so a run that fails is read again."""
    fetch = fetch or F.get_json
    path = path or state_path()
    if me is None:
        me = person_entry(F.PERSON, F.load_json(F.SETTINGS_PATH))
    if everyone is None:
        everyone = everyone_entries()
    state = load_state(path)
    fetched = mailbox.fetch_alerts(set(state["seen_ids"]))
    messages = [m for m in fetched if reads(m, me, everyone)]
    # Mail routed to someone else is done for this person too, so it is not fetched again on every run.
    pending = [m["message_id"] for m in fetched if not wanted_by(m, me, everyone)]
    jobs = []
    mail_by_kind = collections.Counter()
    jobs_by_kind = collections.Counter()
    for msg in messages:
        pending.append(msg["message_id"])
        found = jobs_of(msg["alert_kind"], msg["text"], sent_on(msg["text"], msg.get("date", "")))
        for job in found:
            job["via_alert"] = True
        jobs += found
        mail_by_kind[msg["alert_kind"]] += 1
        jobs_by_kind[msg["alert_kind"]] += len(found)

    for name in dict.fromkeys(j["company"] for j in jobs):
        if needs_check(state, name):
            board, status = find_board(name, fetch)
            if status in ("found", "none"):
                record_check(state, name, board, day)
            if board:
                follow(state, board, day)
    save_state(state, path)

    postings_by_board, out = {}, []
    for job in jobs:
        entry = state["employers"].get(employer_slug(job["company"])) or {}
        board = entry.get("board")
        if not board:
            job["alert_only"] = "no public board"
            out.append(job)
            continue
        key = (board["kind"], board["slug"])
        if key not in postings_by_board:
            try:
                postings_by_board[key] = board_postings(board, fetch)
            except Exception:  # the board is read on the next run
                postings_by_board[key] = None
        postings = postings_by_board[key]
        if postings is None:
            job["alert_only"] = "its board could not be read this run"
            out.append(job)
            continue
        match = next((p for p in postings if title_key(p["title"]) == title_key(job["title"])), None)
        if match:
            out.append({**match, "via_alert": True})
        else:
            job["alert_only"] = "no matching posting on its board"
            out.append(job)

    notes = []
    for kind, spec in KINDS.items():
        if mail_by_kind[kind]:
            notes.append(f"{spec['notes']} read this run: {mail_by_kind[kind]} email(s) with "
                         f"{jobs_by_kind[kind]} job(s).")
    for b in state["followed"]:
        if not b.get("announced"):
            notes.append(f"Employer board followed from an alert: {b['name']} "
                         f"({b['kind'].capitalize()}). It is read on every run from now on.")
    return {"jobs": out, "notes": notes, "pending": pending,
            "watch": with_followed(F.load_json(F.WATCH_PATH), state), "path": path}


def finish_alerts(result):
    """After the digest is sent: the messages read are done, and the followed boards are named."""
    state = load_state(result["path"])
    done = state["seen_ids"] + [i for i in result["pending"] if i not in state["seen_ids"]]
    state["seen_ids"] = done[-SEEN_KEEP:]
    for b in state["followed"]:
        b["announced"] = True
    save_state(state, result["path"])
