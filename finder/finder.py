#!/usr/bin/env python3
"""Daily job finder, piece 1: fetch open job feeds, apply free rules, score the
new jobs with Claude Code (headless `claude -p`), and write a ranked digest file.

Everything about one person lives in people/<name>/: settings.json, watch_list.json, context/,
timeline/, cv.yaml, jobs/, state/ and out/. The finder works for one person at a time; with one
folder in people/ that person is used, otherwise name one with --person.

Run from the project root:
    python3 finder/finder.py                    # fetch, rules, score, digest for today
    python3 finder/finder.py --rules-only       # fetch and rules only; no scoring, seen record unchanged
    python3 finder/finder.py --date 2026-11-01  # name the digest for another date
    python3 finder/finder.py --recheck-rule-drops  # one-time: judge postings an earlier rule dropped again
    python3 finder/finder.py --person <name>    # the person whose folder to use

Standard library only. Settings: people/<name>/settings.json. Companies: people/<name>/watch_list.json.
Output: people/<name>/out/digest-<date>.md. Seen-jobs record: people/<name>/state/seen.json.
Email and the 6:30 AM schedule are in daily.py, not in this file.
"""

import argparse
import collections
import concurrent.futures as cf
import datetime as dt
import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PEOPLE_DIR = os.path.join(ROOT, "people")
# The person the finder works for, set by use_person: their folder and the paths inside it.
PERSON = PERSON_DIR = SETTINGS_PATH = WATCH_PATH = SEEN_PATH = VERDICTS_PATH = OUT_DIR = None
USER_AGENT = "job-search-kit-finder/0.1 (personal job search)"
CLAUDE_FALLBACK = os.path.expanduser("~/.local/bin/claude")
# Adzuna's app ID and key, saved in the macOS keychain by finder/setup_adzuna.py, never in a file.
SECURITY = "/usr/bin/security"
ADZUNA_API = "https://api.adzuna.com/v1/api/jobs"
ADZUNA_SERVICE = "job-search-kit job finder"
ADZUNA_ID_ACCOUNT = "adzuna app id"
ADZUNA_KEY_ACCOUNT = "adzuna app key"


# ---------------------------------------------------------------- people

def people():
    """The names of the folders in people/ that hold a settings.json."""
    if not os.path.isdir(PEOPLE_DIR):
        return []
    return sorted(n for n in os.listdir(PEOPLE_DIR) if os.path.isfile(os.path.join(PEOPLE_DIR, n, "settings.json")))


def only_person():
    """The one person in people/; raises when there is none or more than one, so a run never guesses."""
    names = people()
    if len(names) != 1:
        raise ValueError("name the person with --person; people/ holds "
                         + (", ".join(names) if names else "no folder with a settings.json"))
    return names[0]


def use_person(name):
    """Points every per-person path at people/<name>/."""
    global PERSON, PERSON_DIR, SETTINGS_PATH, WATCH_PATH, SEEN_PATH, VERDICTS_PATH, OUT_DIR
    if name not in people():
        raise ValueError(f"there is no people/{name}/settings.json")
    PERSON, PERSON_DIR = name, os.path.join(PEOPLE_DIR, name)
    SETTINGS_PATH = os.path.join(PERSON_DIR, "settings.json")
    WATCH_PATH = os.path.join(PERSON_DIR, "watch_list.json")
    SEEN_PATH = os.path.join(PERSON_DIR, "state", "seen.json")
    VERDICTS_PATH = os.path.join(PERSON_DIR, "state", "verdicts.json")
    OUT_DIR = os.path.join(PERSON_DIR, "out")


def start_person(name=None):
    """Uses the named person, or the only one in people/. A person already in use is kept as they are."""
    name = name or PERSON or only_person()
    if name != PERSON:
        use_person(name)


# ---------------------------------------------------------------- helpers

def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def get_json(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def plain(text):
    """HTML (possibly entity-escaped) to readable plain text, one block per line."""
    if not text:
        return ""
    text = html.unescape(str(text))
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def iso_date(value):
    """YYYY-MM-DD from an ISO string, epoch milliseconds or epoch seconds; '' when unknown."""
    if value in (None, "", 0):
        return ""
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
            n = float(value)
            if n > 1e11:
                n /= 1000.0
            return dt.datetime.fromtimestamp(n, dt.timezone.utc).date().isoformat()
        return str(value)[:10]
    except (ValueError, OSError, OverflowError):
        return ""


def make_job(source, company, ident, title, url, location, workplace, text, posted, pay_hint=""):
    return {
        "key": f"{source}:{ident}",
        "source": source,
        "company": (company or "").strip(),
        "title": (title or "").strip(),
        "url": url or "",
        "location": (location or "").strip(),
        "workplace": (workplace or "").strip(),
        "text": text or "",
        "pay_hint": pay_hint or "",
        "posted": posted or "",
    }


# ---------------------------------------------------------------- parsers, one per source
# Each takes a decoded API payload, so the tests can run it on saved real responses.

def parse_greenhouse(data, board):
    out = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        offices = [o.get("name", "") for o in (j.get("offices") or []) if isinstance(o, dict)]
        location = "; ".join(x for x in [loc] + offices if x)
        out.append(make_job(
            f"greenhouse:{board['slug']}", board["name"], j.get("id"), j.get("title"), j.get("absolute_url"),
            location, "", plain(j.get("content")), iso_date(j.get("first_published") or j.get("updated_at")),
        ))
    return out


def parse_lever(data, board):
    out = []
    for j in data if isinstance(data, list) else []:
        cats = j.get("categories") or {}
        all_locs = cats.get("allLocations") or []
        location = "; ".join(x for x in [cats.get("location", "")] + list(all_locs) if x)
        text = "\n".join(x for x in [plain(j.get("descriptionPlain") or j.get("description")),
                                      plain(j.get("additionalPlain") or j.get("additional"))] if x)
        out.append(make_job(
            f"lever:{board['slug']}", board["name"], j.get("id"), j.get("text"), j.get("hostedUrl"),
            location, j.get("workplaceType") or "", text, iso_date(j.get("createdAt")),
        ))
    return out


def parse_ashby(data, board):
    out = []
    for j in data.get("jobs", []):
        secondary = []
        for s in j.get("secondaryLocations") or []:
            secondary.append(s.get("location", "") if isinstance(s, dict) else str(s))
        is_remote = str(j.get("isRemote")).lower() == "true"
        workplace = " ".join(x for x in ["remote" if is_remote else "", str(j.get("workplaceType") or "")] if x)
        comp = j.get("compensation") or {}
        comp_text = " ".join(str(comp[k]) for k in ("scrapeableCompensationSalarySummary", "compensationTierSummary")
                             if comp.get(k))
        text = "\n".join(x for x in [plain(j.get("descriptionPlain") or j.get("descriptionHtml")), comp_text] if x)
        out.append(make_job(
            f"ashby:{board['slug']}", board["name"], j.get("id"), j.get("title"), j.get("jobUrl"),
            "; ".join(x for x in [j.get("location", "")] + secondary if x), workplace, text,
            iso_date(j.get("publishedAt")),
        ))
    return out


def parse_remotive(data):
    out = []
    for j in data.get("jobs", []):
        out.append(make_job(
            "remotive", j.get("company_name"), j.get("id"), j.get("title"), j.get("url"),
            j.get("candidate_required_location") or "", "remote", plain(j.get("description")),
            iso_date(j.get("publication_date")), pay_hint=j.get("salary") or "",
        ))
    return out


def parse_remoteok(data):
    out = []
    for j in data if isinstance(data, list) else []:
        if not isinstance(j, dict) or not j.get("position"):
            continue  # the first element is a legal notice, not a job
        pay_hint = ""
        if str(j.get("salary_max") or "0") not in ("0", ""):
            pay_hint = f"${j.get('salary_min')} to ${j.get('salary_max')} per year"
        out.append(make_job(
            "remoteok", j.get("company"), j.get("id"), j.get("position"), j.get("url"),
            j.get("location") or "", "remote", plain(j.get("description")), iso_date(j.get("date")),
            pay_hint=pay_hint,
        ))
    return out


ROLE_HINT_RE = re.compile(r"engineer|developer|designer|scientist|programmer", re.I)


def parse_hn_comments(items):
    """Each top-level comment in the 'Who is hiring' thread is one posting. Its header line is
    'Company | Role | Place | ...' by convention, but the order varies, so the title is the header
    field that names a role and the place is read from all header fields. A post without a
    header has no title or place we can read, so the rules drop it."""
    out = []
    for c in items:
        if not c or c.get("deleted") or c.get("dead") or not c.get("text"):
            continue
        body = plain(c.get("text"))
        first = body.split("\n", 1)[0] if body else ""
        segments = [s.strip() for s in first.split("|")]
        if len(segments) >= 2:
            fields = [s for s in segments[1:4] if s and len(s) <= 120 and not s.lower().startswith("http")]
            role = next((s for s in fields if ROLE_HINT_RE.search(s)), fields[0] if fields else "")
            company, title = segments[0], role
            location = " | ".join(f for f in fields if f != role)
        else:
            company, title, location = "", "", ""
        out.append(make_job(
            "hn", company, c.get("id"), title, f"https://news.ycombinator.com/item?id={c.get('id')}",
            location, "", body, iso_date(c.get("time")),
        ))
    return out


ADZUNA_TITLE_REMOTE_RE = re.compile(r"\bremote\b", re.I)


def parse_adzuna(data):
    """Adzuna's search results. Adzuna gives the employer's city and no work arrangement, so a title
    that says remote is marked remote and its city is dropped: the place rules would otherwise read
    the city as a limit to that state and drop a remote job. A salary Adzuna estimated itself
    (salary_is_predicted) is not shown as the employer's pay."""
    out = []
    for j in (data or {}).get("results", []):
        if not isinstance(j, dict) or not j.get("title"):
            continue
        title = plain(j.get("title"))
        body = plain(j.get("description"))
        city = str((j.get("location") or {}).get("display_name") or "").strip()
        remote = bool(ADZUNA_TITLE_REMOTE_RE.search(title)) and not ONSITE_RE.search(title) \
            and not NON_US_RE.search(title)
        predicted = str(j.get("salary_is_predicted", "0")).strip().lower() in ("1", "true")
        pay_hint = ""
        if not predicted and float(j.get("salary_max") or 0) > 0:
            low = float(j.get("salary_min") or j["salary_max"])
            pay_hint = f"${low:,.0f} to ${float(j['salary_max']):,.0f} per year"
        out.append(make_job(
            "adzuna", (j.get("company") or {}).get("display_name"), j.get("id"), title, j.get("redirect_url"),
            "" if remote else city, "remote" if remote else "", body, iso_date(j.get("created")), pay_hint=pay_hint,
        ))
    return out


# ---------------------------------------------------------------- fetch

def board_url(kind, slug):
    """The public job list of one employer board. Also what a lookup asks: 404 when the slug has no board."""
    if kind == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    if kind == "lever":
        return f"https://api.lever.co/v0/postings/{slug}?mode=json"
    if kind == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
    raise ValueError(kind)


def fetch_board(kind, board):
    parsers = {"greenhouse": parse_greenhouse, "lever": parse_lever, "ashby": parse_ashby}
    if kind not in parsers:
        raise ValueError(kind)
    return parsers[kind](get_json(board_url(kind, board["slug"])), board)


def fetch_hn(max_comments):
    """Official HN API: the latest 'Ask HN: Who is hiring?' thread, from its author's submissions."""
    base = "https://hacker-news.firebaseio.com/v0"
    thread = None
    for sid in get_json(f"{base}/user/whoishiring.json").get("submitted", [])[:12]:
        item = get_json(f"{base}/item/{sid}.json")
        if item and item.get("type") == "story" and str(item.get("title", "")).startswith("Ask HN: Who is hiring"):
            thread = item
            break
    if not thread:
        raise RuntimeError("no 'Ask HN: Who is hiring' thread among recent submissions")
    kids = (thread.get("kids") or [])[:max_comments]
    with cf.ThreadPoolExecutor(max_workers=16) as pool:
        comments = list(pool.map(lambda k: get_json(f"{base}/item/{k}.json"), kids))
    return parse_hn_comments(comments)


class AdzunaError(Exception):
    """Adzuna cannot be searched; the message says what to do and never holds the app ID or key."""


def adzuna_secret(account, label, runner=None):
    """One Adzuna value from the keychain. It travels only on the command's output and is never printed."""
    proc = (runner or subprocess.run)(
        [SECURITY, "find-generic-password", "-s", ADZUNA_SERVICE, "-a", account, "-w"],
        capture_output=True, text=True)
    value = "".join(proc.stdout.split())
    if proc.returncode != 0 or not value:
        raise AdzunaError(f"no Adzuna {label} in the keychain; run python3 finder/setup_adzuna.py")
    return value


def adzuna_url(app_id, app_key, country, query, per_page):
    params = urllib.parse.urlencode({"app_id": app_id, "app_key": app_key, "what": query,
                                     "results_per_page": per_page, "content-type": "application/json"})
    return f"{ADZUNA_API}/{country}/search/1?{params}"


def fetch_adzuna(cfg, runner=None):
    """Adzuna's search for each keyword query in the country. The app ID and key are read from the
    keychain and travel only inside the request URL. A failure is raised as AdzunaError with neither
    the URL nor the key in it (from None drops the chained exception that holds the URL)."""
    app_id = adzuna_secret(ADZUNA_ID_ACCOUNT, "app ID", runner)
    app_key = adzuna_secret(ADZUNA_KEY_ACCOUNT, "app key", runner)
    jobs = []
    for query in cfg["queries"]:
        url = adzuna_url(app_id, app_key, cfg["country"], query, cfg["results_per_page"])
        try:
            data = get_json(url)
        except urllib.error.HTTPError as exc:
            raise AdzunaError(f"Adzuna refused the search with status {exc.code}; check the app ID and key, "
                              "then run python3 finder/setup_adzuna.py") from None
        except Exception as exc:
            raise AdzunaError(f"Adzuna did not answer ({type(exc).__name__})") from None
        jobs += parse_adzuna(data)
    return jobs


def fetch_all(settings, watch):
    jobs, errors = [], []
    enabled = settings["sources"]
    tasks = {}
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        if enabled.get("boards"):
            for kind in ("greenhouse", "lever", "ashby"):
                for board in watch.get(kind, []):
                    tasks[pool.submit(fetch_board, kind, board)] = f"{kind}:{board['slug']}"
        if enabled.get("remotive"):
            tasks[pool.submit(lambda: parse_remotive(get_json("https://remotive.com/api/remote-jobs?category=software-dev")))] = "remotive"
        if enabled.get("remoteok"):
            tasks[pool.submit(lambda: parse_remoteok(get_json("https://remoteok.com/api")))] = "remoteok"
        if enabled.get("hn"):
            tasks[pool.submit(fetch_hn, settings["hn_max_comments"])] = "hn"
        if enabled.get("adzuna"):
            tasks[pool.submit(fetch_adzuna, settings["adzuna"])] = "adzuna"
        for fut in cf.as_completed(tasks):
            label = tasks[fut]
            try:
                jobs.extend(fut.result())
            except Exception as exc:  # one source failing must not stop the run
                errors.append(f"{label}: {type(exc).__name__}: {str(exc)[:160]}")
    return jobs, errors


# ---------------------------------------------------------------- posting links
# A board's API can still list a job whose page no longer opens: on 2026-11-01 Ashby's API listed
# PostHog's Product Engineer while its page answered 404. So before a job is shown, its own link is
# opened, and a job whose page is gone is left out.

GONE_STATUSES = (404, 410)
# Greenhouse sends a closed job's link to the company's careers page instead of answering 404.
GREENHOUSE_HOSTS = ("boards.greenhouse.io", "job-boards.greenhouse.io")
# Alert sites' pages are only linked, never requested (see alerts.py), so their links are not checked.
UNCHECKED_HOSTS = ("linkedin.com", "techjobsforgood.com")


def open_link(url, timeout=20):
    """Opens a posting link as a person's click would, following redirects. Returns (status, the
    address it ended on); an error status is returned, not raised. The page itself is not read."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.geturl()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.geturl() or url


def on_host(url, hosts):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in hosts)


def check_link(job):
    """Whether a posting's link still opens: ("open", ""), ("gone", why), ("unknown", why) when the
    site did not give a clear answer, or ("unchecked", "") for an alert site's page."""
    url = job.get("url") or ""
    if not url:
        return "unknown", "the posting gives no link"
    if on_host(url, UNCHECKED_HOSTS):
        return "unchecked", ""
    try:
        status, final = open_link(url)
    except Exception as exc:  # a timeout or a refused connection says nothing about the job
        return "unknown", f"the site did not answer ({type(exc).__name__})"
    if status in GONE_STATUSES:
        return "gone", f"the page answered {status}, not found"
    ident = str(job.get("key", "")).rsplit(":", 1)[-1]
    if on_host(url, GREENHOUSE_HOSTS) and ident and ident in url and ident not in final:
        parts = urllib.parse.urlsplit(final)
        return "gone", f"the link now opens {parts.hostname}{parts.path} instead of the posting"
    if not 200 <= status < 300:
        return "unknown", f"the site answered {status}"
    return "open", ""


def rows_with_open_links(rows, top_n):
    """The best-ranked rows whose link still opens, up to top_n, checking only as many links as it
    takes. A row whose link could not be checked is kept, with the reason in row["link_note"].
    Returns (shown rows, [(row, why) for each row whose page is gone])."""
    shown, gone, i = [], [], 0
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        while len(shown) < top_n and i < len(rows):
            batch = rows[i:i + top_n - len(shown)]
            i += len(batch)
            for row, (state, why) in zip(batch, pool.map(lambda r: check_link(r["job"]), batch)):
                if state == "gone":
                    gone.append((row, why))
                    continue
                if state == "unknown":
                    row["link_note"] = why
                shown.append(row)
    return shown, gone


def dedupe(jobs):
    """The same posting can appear on a board and a feed; keep the first."""
    seen_ident, out = set(), []
    for j in jobs:
        ident = (j["company"].lower(), j["title"].lower(), j["location"].lower())
        if ident not in seen_ident:
            seen_ident.add(ident)
            out.append(j)
    return out


# ---------------------------------------------------------------- rules (free, no AI)

US_STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Connecticut", "Delaware", "Florida", "Georgia",
    "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland",
    "Massachusetts", "Michigan", "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada",
    "New Hampshire", "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Ohio",
    "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota", "Tennessee",
    "Texas", "Utah", "Vermont", "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming",
]
US_ABBR = ("AL AK AZ AR CA CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC "
           "ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY").split()

REMOTE_RE = re.compile(r"\bremote|\banywhere\b|work from home|\bwfh\b|\bdistributed\b", re.I)
ONSITE_RE = re.compile(r"\b(hybrid|on[- ]?site|in[- ]office|office[- ]based)\b", re.I)
NON_US_RE = re.compile(
    r"\b(canada|toronto|vancouver|montreal|united kingdom|uk|london|europe|eu|emea|india|bangalore|bengaluru|"
    r"apac|asia|germany|berlin|brazil|mexico|latam|latin america|australia|sydney|poland|spain|ireland|dublin|"
    r"netherlands|amsterdam|france|paris|japan|tokyo|singapore|israel|argentina|colombia|philippines|pakistan|"
    r"romania|ukraine|portugal|lisbon|italy|sweden|norway|denmark|finland|switzerland|nigeria|kenya|"
    r"south africa|new zealand|middle east)\b", re.I)
US_OK_RE = re.compile(r"\b(us|usa|u\.s\.a?|united states|north america|america|worldwide|global|anywhere)\b", re.I)
REGION_LIMIT_RE = re.compile(r"\b(west coast|east coast|northeast|southeast|southwest|midwest|pacific time|eastern time|central time)\b", re.I)
# The states a region names, so a region that includes the person's home state passes. A region not listed
# here is dropped unless the posting names the home state.
REGION_STATES = {"west coast": {"CA", "OR", "WA"}}
VAGUE_LIMIT_RE = re.compile(r"\b(select countries|specific countries|eligible|based in|residents of)\b", re.I)
STATE_NAME_RE = re.compile(r"\b(" + "|".join(US_STATES) + r")\b", re.I)
STATE_ABBR_RE = re.compile(r"(?:,|\()\s?(" + "|".join(US_ABBR) + r")\b")
ADDRESS_RE = re.compile(
    r"\b\d{2,5}\s+(?:[NSEW]\.?\s+)?[A-Z][\w.]*(?:\s+[A-Z][\w.]*)*\s+"
    r"(?:St|Street|Ave|Avenue|Blvd|Boulevard|Way|Rd|Road|Pkwy|Parkway|Dr|Drive|Ln|Lane|Ct|Court|Pl|Place|"
    r"Plaza|Sq|Square|Wy|Circle|Cir)\b")
PAY_RE = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s?([kK])?")
PAY_UNIT_RE = re.compile(r"(hour|\bhr\b|month|\bmo\b|year|\byr\b|annum|annually)", re.I)


def phrase_re(phrases):
    """Matches any phrase as a whole word or phrase; phrases are regular expressions. An empty list
    matches nothing, as phrase_search does."""
    if not phrases:
        return re.compile(r"(?!)")
    return re.compile(r"\b(?:" + "|".join(phrases) + r")\b", re.I)


def phrase_search(phrases, text):
    """The first phrase found in text, or None; an empty list finds nothing."""
    return phrase_re(phrases).search(text) if phrases else None


def home_state_re(home):
    """The person's home state by name, ", AB" or "AB 12345"."""
    name, abbr = re.escape(home["name"]), re.escape(home["abbr"])
    return re.compile(rf"\b{name}\b|,\s*{abbr}\b|\b{abbr}\s+\d{{5}}\b", re.I)


def remote_verdict(loc, rules):
    """Remote US: open to someone in the person's home state, not limited to another country, to
    states or regions without that state, or to countries the posting does not name as US."""
    home = rules["home_state"]
    home_re = home_state_re(home)
    if NON_US_RE.search(loc) and not US_OK_RE.search(loc):
        return False, "remote limited to another country"
    if (STATE_NAME_RE.search(loc) or STATE_ABBR_RE.search(loc)) and not home_re.search(loc) and not US_OK_RE.search(loc):
        return False, f"remote limited to states that exclude {home['name']}"
    region = REGION_LIMIT_RE.search(loc)
    if region and not home_re.search(loc) and home["abbr"] not in REGION_STATES.get(region.group(1).lower(), ()):
        return False, f"remote limited to a US region that excludes {home['name']}"
    if VAGUE_LIMIT_RE.search(loc) and not US_OK_RE.search(loc):
        return False, "remote limited to countries the posting does not name as US"
    return True, ""


def address_check_label(rules):
    """The places whose office address the scorer checks, as one phrase: "A or B"."""
    return " or ".join(rules["commute_address_check"])


def place_verdict(job, rules):
    """Returns (passes, drop_reason, place_flags, needs_address_check)."""
    loc = f"{job['location']} {job['workplace']}".strip()
    if REMOTE_RE.search(loc):
        remote_ok, remote_reason = remote_verdict(loc, rules)
        if remote_ok:
            return True, "", ["Remote US"], False  # a US-remote option counts even beside an office
        if not ONSITE_RE.search(loc):
            return False, remote_reason, [], False
    # Hybrid or on-site with no usable remote option: only the commute area counts.
    if NON_US_RE.search(loc):
        return False, "office outside the US", [], False
    inside = phrase_search(rules["commute_in_area"], loc)
    if inside:
        return True, "", [f"{inside.group(0)} (commute area)"], False
    if phrase_search(rules["commute_out_of_area"], loc):
        return False, "office outside the commute area", [], False
    if phrase_search(rules["commute_address_check"], loc):
        places = address_check_label(rules)
        if ADDRESS_RE.search(f"{loc} {job['text'][:4000]}"):
            return True, "", [f"{places}, office address to check"], True
        return True, "", [f"{places}, office address unknown"], False
    return False, "office not in the commute area", [], False


def pay_values(text):
    """Annual dollar figures found in text; hourly and monthly figures are converted."""
    values = []
    for m in PAY_RE.finditer(text or ""):
        raw = float(m.group(1).replace(",", ""))
        if m.group(2):
            raw *= 1000.0
        unit = PAY_UNIT_RE.search(text[m.end(): m.end() + 25])
        if unit:
            u = unit.group(1).lower()
            if u.startswith("hour") or u.startswith("hr"):
                raw *= 2080
            elif u.startswith("month") or u == "mo":
                raw *= 12
        if 15000 <= raw <= 600000:
            values.append(raw)
    return values


def pay_verdict(job, rules):
    """Returns (passes, drop_reason, pay_flags). A posting below the floor passes only if the
    scorer then marks the company mission-driven (see main); a keyword cannot judge that."""
    values = pay_values(f"{job['pay_hint']} {job['text']}")
    if not values:
        return True, "", ["pay not listed"]
    floor = rules.get("pay_floor")
    # A null floor (settings rules.pay_floor, no number given yet) means no posting is below it.
    if floor is None or max(values) >= floor:
        return True, "", []
    return True, "", ["below your pay floor"]


def check_rules(job, rules):
    """Free rules, no AI. Returns (passes, drop_reason, place_flags, pay_flags, needs_address_check).
    A job from the person's own alerts skips the title and level rules when rules.alert_title_level is
    "skip": the saved search in the alert already chose it. The place rule always applies."""
    if not (job.get("via_alert") and rules.get("alert_title_level") == "skip"):
        if not phrase_search(rules["title_patterns"], job["title"]):
            return False, "title not a target role", [], [], False
        if phrase_search(rules["level_exclude"], job["title"]):
            return False, f"level outside {rules['level_label']}", [], [], False
    place_ok, place_reason, place_flags, address_check = place_verdict(job, rules)
    if not place_ok:
        return False, place_reason, [], [], False
    pay_ok, pay_reason, pay_flags = pay_verdict(job, rules)
    if not pay_ok:
        return False, pay_reason, [], [], False
    return True, "", place_flags, pay_flags, address_check


# ---------------------------------------------------------------- scoring (Claude Code, headless)

# How a digest line names the source of a job that came from an alert email.
ALERT_LABELS = {"tjfg-alert": "Tech Jobs for Good alert", "linkedin-alert": "LinkedIn alert"}

# The size block of settings.json (see size_settings). A folder with the block gets these lines in the
# scorer's prompt; a folder without it gets the prompt the finder has always sent.
SIZE_KEYS = ("small_max", "very_large_min", "small_bonus", "very_large_penalty", "known")
SIZE_GUESS_FIELD = ('- "size_guess": "small", "mid", "large" or "unknown". Use "unknown" when the posting gives '
                    'no evidence.')
SIZE_EMPLOYEES_FIELD = ('- "employees": the company\'s rough number of employees, as a whole number, from the posting '
                        'and the company\'s name. Use null when neither gives evidence.')
SMALLER_BONUS = ", and a smaller company"

PROMPT = """You are scoring job postings for one candidate. Use only the candidate profile below. Do not invent facts about the candidate or the companies.

<<TARGET>>
Bonus: a role that combines building with product direction<<SMALLER_BONUS>>. A bonus can raise the score by at most one point. It never excludes a job.
Pay and place are already checked by rules before you see the job. Do not score on pay or place, except as the inside_boundary field asks.
Stack: each job has a "stack" line, counted by free code from the job's full posting text. If it says "Main language: Node.js/TypeScript.", lower the score by <<STACK_PENALTY>> point (never below 1) and put "Node.js/TypeScript as the main stack" first in gaps, ahead of any other gap. For any other stack line, the stack does not change the score or the gaps.

For each job return one object with these keys:
- "key": copy exactly from the input.
- "score": integer 1 to 5. 5 is a strong fit, 1 is off target.
- "reason": one line, at most 25 words, on why it fits or does not.
- "gaps": one line on what the posting asks for that the profile lacks, or "none".
- "product_direction": true if the role combines building with product direction.
<<SIZE_FIELD>>
- "inside_boundary": "yes", "no" or "unknown" when the job's office is in <<CHECK_PLACES>> and the posting text gives an office address. Use "not_applicable" otherwise. "no" means the office is <<OUTSIDE>>.
- "mission": true only if the company's mission is clearly mission-driven, such as a nonprofit or a public-benefit, climate, water or health-access company. Otherwise false. Shared words like "education" in benefits lists do not count.

Return only a JSON array of these objects. No prose, no code fences.

EARLIER VERDICTS are the candidate's own yes and no decisions on past postings, with reasons. Use them to learn what the candidate wants and rejects. Never copy one.
<<VERDICTS>>

CANDIDATE PROFILE
<<PROFILE>>

JOBS
<<JOBS>>
"""


def build_profile():
    """The person's career context and timeline files, each labelled by its path in their folder."""
    parts = []
    paths = [os.path.join(PERSON_DIR, "context", "career_context.md")]
    paths += sorted(glob.glob(os.path.join(PERSON_DIR, "timeline", "*.yaml")))
    for path in paths:
        with open(path, encoding="utf-8") as f:
            parts.append(f"=== {os.path.relpath(path, PERSON_DIR)} ===\n{f.read()}")
    return "\n\n".join(parts)


def claude_binary():
    return shutil.which("claude") or CLAUDE_FALLBACK


def extract_json_array(text):
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end < start:
        raise ValueError("scorer reply has no JSON array")
    return json.loads(text[start:end + 1])


def claude_call(prompt, timeout=1800):
    """One headless Claude Code call on the signed-in Claude plan, with tools disabled. The prompt goes
    on stdin and the JSON envelope comes back; raises on any failure."""
    proc = subprocess.run(
        [claude_binary(), "-p", "--output-format", "json", "--no-session-persistence", "--tools", ""],
        input=prompt, capture_output=True, text=True, cwd=ROOT, timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr.strip()[-300:]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("is_error"):
        raise RuntimeError(f"claude reported an error: {str(envelope.get('result'))[:300]}")
    return envelope


def stack_scan(job, stack):
    """Free scan of the whole posting (title and full text, not the scorer's cut) for the stack words.
    Returns the stack line the scorer and the digest read. Node.js or TypeScript is the main language
    when its mentions outnumber the preferred-stack mentions."""
    text = f"{job['title']}\n{job['text']}"
    prefer = collections.Counter(m.group(0).lower() for m in phrase_re(stack["prefer"]).finditer(text))
    against = collections.Counter(m.group(0).lower() for m in phrase_re(stack["against"]).finditer(text))
    main_against = sum(against.values()) > sum(prefer.values()) and sum(against.values()) > 0

    def terms(counts):
        return ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none"

    return {
        "line": (f"Preferred stack terms: {terms(prefer)}. Node.js/TypeScript terms: {terms(against)}. "
                 f"Main language: {'Node.js/TypeScript' if main_against else 'not Node.js/TypeScript'}."),
        "main_against": main_against,
    }


def size_settings(settings):
    """The size block of settings.json, or None for a folder without one. Without it the finder scores,
    ranks and writes its digest as it did before the block existed."""
    block = settings.get("size")
    if block is None:
        return None
    missing = [k for k in SIZE_KEYS if k not in block]
    if missing:
        raise ValueError(f"settings.json size block is missing: {', '.join(missing)}")
    if not isinstance(block["known"], dict):
        raise ValueError("settings.json size.known must be an object of company name to employee count")
    return block


def score_batch(profile, verdicts, batch, settings):
    """One headless Claude Code call. Tools are disabled; the profile and jobs travel on stdin."""
    payload = [{
        "key": j["key"], "title": j["title"], "company": j["company"], "location": j["location"],
        "workplace": j["workplace"], "posted": j["posted"], "pay": j["pay_hint"],
        "stack": stack_scan(j, settings["stack"])["line"],
        "text": j["text"][:settings["scorer_text_chars"]],
    } for j in batch]
    rules = settings["rules"]
    size = size_settings(settings)
    prompt = (PROMPT.replace("<<TARGET>>", settings["scorer"]["target"])
              .replace("<<SMALLER_BONUS>>", "" if size else SMALLER_BONUS)
              .replace("<<SIZE_FIELD>>", SIZE_EMPLOYEES_FIELD if size else SIZE_GUESS_FIELD)
              .replace("<<CHECK_PLACES>>", address_check_label(rules))
              .replace("<<OUTSIDE>>", rules["commute_boundary"]["outside"])
              .replace("<<PROFILE>>", profile).replace("<<VERDICTS>>", verdicts)
              .replace("<<STACK_PENALTY>>", str(settings["stack"]["against_penalty"]))
              .replace("<<JOBS>>", json.dumps(payload, ensure_ascii=False, indent=1)))
    envelope = claude_call(prompt)
    results = {}
    for item in extract_json_array(envelope.get("result", "")):
        if isinstance(item, dict) and item.get("key"):
            results[item["key"]] = item
    return results, envelope.get("usage") or {}, envelope.get("total_cost_usd")


# ---------------------------------------------------------------- state and digest

def load_seen():
    return load_json(SEEN_PATH) if os.path.exists(SEEN_PATH) else {"jobs": {}}


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def save_seen(seen):
    save_json(SEEN_PATH, seen)


def load_verdicts():
    """The person's yes and no decisions, oldest first: {verdict, key, company, title, reason, date}."""
    return load_json(VERDICTS_PATH) if os.path.exists(VERDICTS_PATH) else []


def verdict_text(verdicts, limit=40):
    """The most recent verdicts as lines for the scorer's prompt."""
    lines = []
    for v in verdicts[-limit:]:
        because = f", because {v['reason']}" if v.get("reason") else ""
        lines.append(f"- {v['verdict']}: {v['company']} | {v['title']}{because}")
    return "\n".join(lines) or "(none yet)"


def whole_number(value):
    """An employee count as a whole number, or None when there is none or it is not a count."""
    if value is None or isinstance(value, bool):
        return None
    try:
        n = int(float(str(value).replace(",", "").strip()))
    except (ValueError, OverflowError):
        return None
    return n if n >= 0 else None


def size_read(job, scored, size):
    """(rank change, Size line) for one scored job. Without a size block the rank change is the old half
    point for a scorer's "small" guess and there is no Size line. With one, the count comes from the
    person's own list (company name, ignoring case) and otherwise from the scorer's estimate; the band
    sets the rank change. "Up to small_max" is small; "more than very_large_min" is very large."""
    if size is None:
        return (0.5 if scored.get("size_guess") == "small" else 0.0), None
    name = str(job.get("company") or "").strip().lower()
    known = {str(k).strip().lower(): v for k, v in size["known"].items()}
    if name in known:
        employees, source, about = whole_number(known[name]), "your list", ""
    else:
        employees, source, about = whole_number(scored.get("employees")), "scorer's estimate", "about "
    if employees is None:
        return 0.0, "Size: unknown; neither the posting nor your list gives a count."
    if employees <= size["small_max"]:
        band, change = "small", size["small_bonus"]
    elif employees > size["very_large_min"]:
        band, change = "very large", -size["very_large_penalty"]
    else:
        band, change = "mid", 0.0
    return change, f"Size: {about}{employees:,} employees, {band}, {source}."


def rank_value(row):
    """Score, plus the size change, plus half a point for building with product direction."""
    return row["score"] + row["size_change"] + (0.5 if row["product_direction"] else 0)


def collapse_roles(rows):
    """One company posting the same title under several locations is one role: keep the best-ranked
    row, which comes first. Returns (rows kept, how many were collapsed)."""
    kept, seen_roles, collapsed = [], set(), 0
    for r in rows:
        role = (r["job"]["company"].lower(), r["job"]["title"].lower())
        if role in seen_roles:
            collapsed += 1
            continue
        seen_roles.add(role)
        kept.append(r)
    return kept, collapsed


def pay_text(job, pay_flags):
    vals = pay_values(f"{job['pay_hint']} {job['text']}")
    if vals:
        low, high = min(vals), max(vals)
        text = f"${low:,.0f} to ${high:,.0f} a year" if low != high else f"${high:,.0f} a year"
        extra = [f for f in pay_flags if "below" in f]
        return "; ".join([text] + extra)
    return "pay not listed"


def render_item(n, row):
    job, s = row["job"], row["scored"]
    place = job["location"] or job["workplace"] or "place not stated"
    source = ALERT_LABELS.get(job["source"], job["source"])
    return [
        f"{n}. **{job['title']}**, {job['company']} (score {row['score']}/5)",
        f"   - Place: {place}. {'; '.join(row['place_flags']) or 'in area'}.",
        f"   - Pay: {pay_text(job, row['pay_flags'])}.",
        *([f"   - {row['size_line']}"] if row.get("size_line") else []),
        f"   - Stack: {row['stack']}",
        f"   - Why: {s.get('reason', '')}",
        f"   - Gaps: {s.get('gaps') or 'none'}",
        f"   - Source: {source}; posted {job['posted'] or 'date not given'}.",
        *([f"   - Scored from the alert only: {job['alert_only']}."] if job.get("alert_only") else []),
        f"   - Link: {job['url']}"
        + (f" (the finder could not check that it opens: {row['link_note']})" if row.get("link_note") else ""),
        "",
    ]


def shown_record(n, row):
    """What a reply needs to act on item n later: the posting and the scorer's reasons."""
    job, s = row["job"], row["scored"]
    keep = ("key", "source", "company", "title", "url", "location", "workplace", "posted", "text", "pay_hint")
    rec = {k: job[k] for k in keep}
    rec.update({"n": n, "score": row["score"], "reason": s.get("reason", ""), "gaps": s.get("gaps", ""),
                "place_flags": row["place_flags"], "pay_flags": row["pay_flags"]})
    return rec


def build_digest_text(day, shown, counts, stats, errors, notes):
    if stats["new"] == 0:
        return "No new jobs since the last run.\n"
    lines = [f"# Job digest, {day}", ""]
    lines.append(f"Fetched {stats['fetched']} postings from {stats['sources']} sources. "
                 f"New since the last run: {stats['new']}. Passed the rules: {stats['passed']}. "
                 f"Scored: {stats['scored']}. Shown: {len(shown)}.")
    lines.append("")
    if not shown:
        lines.append("No new job scored 3 or higher with a link that still opens." if stats.get("link_gone")
                     else "No new job scored 3 or higher.")
    for n, row in enumerate(shown, 1):
        lines.extend(render_item(n, row))
    lines += ["---"]
    if counts:
        lines.append("Dropped by rules: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()) + ".")
    if stats["same_role_collapsed"]:
        lines.append(f"Same company and title under other locations, listed once: {stats['same_role_collapsed']}.")
    if stats["below_cut"]:
        lines.append(f"Scored but not shown (under score 3, or past the top {stats['top_n']}): {stats['below_cut']}.")
    if stats.get("link_gone"):
        lines.append("Left out because the posting page no longer opens: " + "; ".join(stats["link_gone"]) + ".")
    if errors:
        lines.append("Sources that failed this run: " + "; ".join(errors) + ".")
    lines.extend(notes)
    return "\n".join(lines) + "\n"


def write_digest(path, day, shown, counts, stats, errors, notes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(build_digest_text(day, shown, counts, stats, errors, notes))


# ---------------------------------------------------------------- run

def judged_now(job, seen, recheck):
    """Whether this run judges the posting: an unseen one always. The one-time re-check also judges a
    posting an earlier rule dropped, once: it is marked 'rechecked' after that run."""
    rec = seen["jobs"].get(job["key"])
    if rec is None:
        return True
    return recheck and str(rec.get("decision", "")).startswith("rule:") and not rec.get("rechecked")


def run(day, rules_only=False, persist=True, recheck=False, alerts=None):
    """One finder run: fetch, rules, score, digest. Returns what the daily run needs: the digest
    text, the shown postings as records, the stats and the exit code (2 when scoring failed).
    With persist=False the seen-jobs record is not saved, so the next run still sees these postings.
    With recheck=True (the one-time re-check) postings an earlier rule dropped are judged again."""
    settings = load_json(SETTINGS_PATH)
    rules = settings["rules"]
    size = size_settings(settings)
    watch = (alerts or {}).get("watch") or load_json(WATCH_PATH)
    seen = load_seen()

    jobs, errors = fetch_all(settings, watch)
    fetched = dedupe(jobs + list((alerts or {}).get("jobs", [])))
    new = [j for j in fetched if judged_now(j, seen, recheck)]
    stats = {"fetched": len(fetched), "sources": len({j["source"].split(":")[0] for j in fetched}),
             "new": len(new), "passed": 0, "scored": 0, "below_cut": 0, "same_role_collapsed": 0,
             "top_n": settings["digest_top_n"]}
    print(f"fetched {stats['fetched']} postings from {stats['sources']} sources; {stats['new']} new.")
    for e in errors:
        print(f"source failed: {e}")

    counts = collections.Counter()
    decisions = {}
    passing = []
    for j in new:
        ok, reason, place_flags, pay_flags, address_check = check_rules(j, rules)
        if not ok:
            counts[reason] += 1
            decisions[j["key"]] = f"rule: {reason}"
            continue
        passing.append({"job": j, "place_flags": place_flags, "pay_flags": pay_flags, "address_check": address_check})
    stats["passed"] = len(passing)

    if rules_only:
        for p in passing:
            j = p["job"]
            print(f"  PASS {j['company']} | {j['title']} | {j['location'] or j['workplace']} | "
                  f"{'; '.join(p['place_flags'] + p['pay_flags'])} | {j['url']}")
        print(f"rules-only: {stats['passed']} pass, {len(new) - stats['passed']} dropped; no scoring, seen record unchanged.")
        print("dropped by rules: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()))
        return {"rc": 0, "text": "", "shown": [], "stats": stats, "errors": errors, "new": len(new)}

    profile = build_profile()
    verdicts = verdict_text(load_verdicts())
    results, failed_keys, notes = {}, set(), list((alerts or {}).get("notes", []))
    if recheck:
        notes.append(f"One-time re-check of postings dropped by an earlier rule: {len(new)} judged again.")
    usage_total, cost_total = collections.Counter(), 0.0
    batch_size = settings["scorer_batch_size"]
    for start in range(0, len(passing), batch_size):
        batch = [p["job"] for p in passing[start:start + batch_size]]
        try:
            res, usage, cost = score_batch(profile, verdicts, batch, settings)
        except Exception as exc:  # those jobs stay new, so the next run retries them
            failed_keys.update(j["key"] for j in batch)
            notes.append(f"Scoring failed for {len(batch)} jobs; they stay new and will be retried: "
                         f"{type(exc).__name__}: {str(exc)[:200]}")
            print(notes[-1])
            continue
        results.update(res)
        usage_total.update({k: v for k, v in usage.items() if isinstance(v, int)})
        cost_total += float(cost or 0)

    rows = []
    for p in passing:
        j = p["job"]
        if j["key"] in failed_keys:
            continue
        s = results.get(j["key"])
        if s is None:
            decisions[j["key"]] = "unscored: no result returned"
            continue
        try:
            s["score"] = int(s.get("score"))
        except (TypeError, ValueError):
            decisions[j["key"]] = "unscored: score not a number"
            continue
        boundary = rules["commute_boundary"]
        if s.get("inside_boundary") == "no":
            counts[f"office {boundary['outside']} (scorer)"] += 1
            decisions[j["key"]] = f"rule: office {boundary['outside']} (scorer)"
            continue
        pay_flags = p["pay_flags"]
        if "below your pay floor" in pay_flags:
            if s.get("mission") is not True:
                counts["pay below your floor, not mission-driven"] += 1
                decisions[j["key"]] = "rule: pay below floor, not mission-driven (scorer)"
                continue
            pay_flags = ["below your pay floor, mission-driven"]
        place_flags = p["place_flags"]
        if p["address_check"]:  # an address-check place with an address: the scorer read it
            places = address_check_label(rules)
            place_flags = [f"{places}, office {boundary['inside']} per the posting"
                           if s.get("inside_boundary") == "yes"
                           else f"{places}, office address not clear from the posting"]
        decisions[j["key"]] = "scored"
        size_change, size_line = size_read(j, s, size)
        rows.append({"job": j, "scored": s, "score": s["score"], "place_flags": place_flags,
                     "pay_flags": pay_flags, "size_change": size_change, "size_line": size_line,
                     "product_direction": bool(s.get("product_direction")),
                     "stack": stack_scan(j, settings["stack"])["line"]})
    stats["scored"] = len(rows)

    ranked = sorted(rows, key=lambda r: (-rank_value(r), r["job"]["posted"] or ""))
    unique, stats["same_role_collapsed"] = collapse_roles(ranked)
    eligible = [r for r in unique if r["score"] >= settings["digest_min_score"]]
    shown_rows, gone = rows_with_open_links(eligible, settings["digest_top_n"])
    for r, why in gone:
        decisions[r["job"]["key"]] = f"link gone: {why}"
    stats["link_gone"] = [f"{r['job']['company']}, {r['job']['title']} ({why})" for r, why in gone]
    shown = [shown_record(n, r) for n, r in enumerate(shown_rows, 1)]
    stats["below_cut"] = len(unique) - len(shown_rows) - len(gone)
    if usage_total or cost_total:
        input_tokens = (usage_total.get("input_tokens", 0) + usage_total.get("cache_creation_input_tokens", 0)
                        + usage_total.get("cache_read_input_tokens", 0))
        notes.append(f"Scorer usage: input {input_tokens} tokens (including cached), "
                     f"output {usage_total.get('output_tokens', 0)} tokens"
                     + (f", API-equivalent cost ${cost_total:.4f}." if cost_total else "."))

    text = build_digest_text(day, shown_rows, counts, stats, errors, notes)
    # The re-check writes its own digest, so the morning digest already emailed for this date is kept.
    digest_path = os.path.join(OUT_DIR, f"digest-{day}{'-recheck' if recheck else ''}.md")
    # A run with persist=False (--no-send) writes no file: its digest is only returned and printed.
    if not persist:
        pass
    elif stats["new"] == 0 and os.path.exists(digest_path):
        print("No new jobs since the last run; keeping the digest already written for this date.")
    else:
        write_digest(digest_path, day, shown_rows, counts, stats, errors, notes)

    for j in new:
        if j["key"] in decisions:
            prior = seen["jobs"].get(j["key"], {})
            rec = {"first_seen": prior.get("first_seen", day), "company": j["company"], "title": j["title"],
                   "decision": decisions[j["key"]]}
            if recheck:
                rec["rechecked"] = day
            seen["jobs"][j["key"]] = rec
    if persist:
        save_seen(seen)
    print(f"scored {stats['scored']}; shown {len(shown)}; digest: {digest_path}")
    return {"rc": 2 if failed_keys else 0, "text": text, "shown": shown, "stats": stats,
            "errors": errors, "new": len(new), "digest_path": digest_path}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", default=dt.date.today().isoformat(), help="digest date, YYYY-MM-DD (default: today)")
    ap.add_argument("--rules-only", action="store_true", help="fetch and apply rules only; no scoring; seen record unchanged")
    ap.add_argument("--recheck-rule-drops", action="store_true",
                    help="one-time: judge again postings an earlier rule dropped; those that now pass are scored "
                         "(spends the plan's allowance); each is re-checked once")
    ap.add_argument("--person", help="the folder in people/ to use (default: the only one)")
    args = ap.parse_args(argv)
    start_person(args.person)
    return run(args.date, rules_only=args.rules_only, recheck=args.recheck_rule_drops)["rc"]


if len(people()) == 1:  # one person: every path points at their folder from the start
    use_person(people()[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
