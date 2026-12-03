"""Replies, picks and drafts for the daily job finder.

A reply such as "1 yes, 3 no too senior" is read on the next run when the digest came by email,
or typed into the chat when the digest is read in the app (`python3 finder/picks.py "1 yes, 3 no"`,
which applies it to the newest in-app digest). A yes saves the posting as jobs/<company>_<role>/
with the posting and an evaluation, then a draft cv.yaml and PDF are made on a later run (at most
a few a morning). A no is kept with its reason, and the scorer reads the recent verdicts. Drafts
follow AGENTS.md: only facts from context/ and timeline/, no em dashes, rendered with make
pdf-tailored, and left uncommitted for review.

Everything here is for one person, in their folder people/<name>/: jobs/, context/, timeline/,
cv.yaml and state/. Standard library only. State lives in people/<name>/state/: picks.json,
digests.json, replies.json and verdicts.json (the last one is shared with finder.py).
"""

import argparse
import datetime as dt
import glob
import os
import re
import subprocess
import sys
import unicodedata

import finder as F

# The person's paths, set by use_person: picks.json maps a job key to its folder, saved day and draft
# status; digests.json a digest Message-ID to its day and the postings shown; replies.json holds the
# last alerts-inbox UID read for this person.
PICKS_PATH = DIGESTS_PATH = REPLIES_PATH = JOBS_DIR = None
DIGESTS_KEEP = 14
POSTING_CHARS = 30000



def use_person(name):
    """Points the finder and every path here at people/<name>/."""
    global PICKS_PATH, DIGESTS_PATH, REPLIES_PATH, JOBS_DIR
    F.use_person(name)
    state = os.path.join(F.PERSON_DIR, "state")
    PICKS_PATH = os.path.join(state, "picks.json")
    DIGESTS_PATH = os.path.join(state, "digests.json")
    REPLIES_PATH = os.path.join(state, "replies.json")
    JOBS_DIR = os.path.join(F.PERSON_DIR, "jobs")


def start_person(name=None):
    """Uses the named person, or the only one in people/."""
    before = F.PERSON
    F.start_person(name)
    if F.PERSON != before or JOBS_DIR is None:
        use_person(F.PERSON)


if F.PERSON:
    use_person(F.PERSON)

NUMBERED_RE = re.compile(r"^\s*(\d{1,2})\s*[:.)\-]?\s*(yes|no|skip|y|n)\b\s*[:,;.\-]?\s*(.*)$", re.I)
WORD_FIRST_RE = re.compile(r"^\s*(yes|no|skip|y|n)\s+(\d{1,2})\b\s*[:,;.\-]?\s*(.*)$", re.I)
VERDICT_WORDS = {"y": "yes", "yes": "yes", "n": "no", "no": "no", "skip": "skip"}


# ---------------------------------------------------------------- reading a reply

def reply_part(text):
    """The reply the person typed: quoted lines and the message they quote are dropped."""
    kept = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(">"):
            continue
        if re.match(r"^On .+ wrote:\s*$", stripped) or stripped.startswith("-----Original Message") \
                or re.match(r"^From:\s", stripped):
            break
        kept.append(line)
    return "\n".join(kept)


def parse_verdicts(text):
    """[{n, verdict, reason}] from lines such as "1 yes", "3 no too senior" or "yes 2".
    A segment that is not a verdict continues the previous reason, so commas in a reason are kept."""
    out = []
    for seg in re.split(r"[\n;,]+", text or ""):
        seg = seg.strip()
        if not seg:
            continue
        m = NUMBERED_RE.match(seg)
        if m:
            out.append({"n": int(m.group(1)), "verdict": VERDICT_WORDS[m.group(2).lower()],
                        "reason": m.group(3).strip()[:200]})
            continue
        m = WORD_FIRST_RE.match(seg)
        if m:
            out.append({"n": int(m.group(2)), "verdict": VERDICT_WORDS[m.group(1).lower()],
                        "reason": m.group(3).strip()[:200]})
            continue
        if out and out[-1]["reason"] is not None:
            out[-1]["reason"] = f"{out[-1]['reason']}, {seg}".strip(", ")[:200]
    return out


# ---------------------------------------------------------------- state

def load_state():
    picks = F.load_json(PICKS_PATH) if os.path.exists(PICKS_PATH) else {}
    digests = F.load_json(DIGESTS_PATH) if os.path.exists(DIGESTS_PATH) else {}
    replies = F.load_json(REPLIES_PATH) if os.path.exists(REPLIES_PATH) else {"last_uid": 0}
    return {"picks": picks, "digests": digests, "replies": replies, "verdicts": F.load_verdicts()}


def save_state(state):
    F.save_json(PICKS_PATH, state["picks"])
    F.save_json(DIGESTS_PATH, state["digests"])
    F.save_json(REPLIES_PATH, state["replies"])
    F.save_json(F.VERDICTS_PATH, state["verdicts"])


def remember_digest(state, message_id, day, shown):
    """Keeps the postings a digest showed, so a reply's numbers mean what the person saw."""
    kept = [{**rec, "text": (rec.get("text") or "")[:POSTING_CHARS]} for rec in shown]
    state["digests"][message_id] = {"date": day, "shown": kept}
    for old in sorted(state["digests"], key=lambda m: state["digests"][m]["date"])[:-DIGESTS_KEEP]:
        del state["digests"][old]


# ---------------------------------------------------------------- job folders

def slug(text, limit):
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")
    return s[:limit].rstrip("_") or "job"


def folder_name(item, picks):
    """jobs/<company>_<role>, unique: another job already in that folder gets a number."""
    base = f"{slug(item['company'], 30)}_{slug(item['title'], 48)}"
    name, n = base, 2
    while os.path.exists(os.path.join(JOBS_DIR, name)) and \
            not any(p["folder"] == name and k == item["key"] for k, p in picks.items()):
        name, n = f"{base}_{n}", n + 1
    return name


def posting_md(item, day):
    return "\n".join([
        f"# {item['title']}, {item['company']}",
        "",
        f"- Source: {item['source']}",
        f"- Link: {item['url']}",
        f"- Place: {item['location'] or item['workplace'] or 'not stated'}",
        f"- Pay: {item['pay_hint'] or 'not listed'}",
        f"- Posted: {item['posted'] or 'date not given'}",
        f"- Saved from the digest of {day}",
        "",
        "## Posting text",
        "",
        item["text"].strip(),
        "",
    ])


def evaluation_md(item, day):
    return "\n".join([
        f"# Evaluation, {item['company']}, {item['title']}",
        "",
        f"- Scored {item['score']}/5 by the daily finder on {day}.",
        f"- Why: {item['reason'] or 'none given'}",
        f"- Gaps: {item['gaps'] or 'none given'}",
        f"- Place: {'; '.join(item['place_flags']) or 'in area'}",
        f"- Pay: {'; '.join(item['pay_flags']) or 'not flagged'}",
        "",
    ])


def save_pick(item, state, day):
    """Writes the job folder for a yes pick, with the posting and an evaluation. Returns the folder."""
    picks = state["picks"]
    if item["key"] in picks:
        return picks[item["key"]]["folder"], False
    name = folder_name(item, picks)
    path = os.path.join(JOBS_DIR, name)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, f"{name}.md"), "w", encoding="utf-8") as f:
        f.write(posting_md(item, day))
    with open(os.path.join(path, "evaluation.md"), "w", encoding="utf-8") as f:
        f.write(evaluation_md(item, day))
    picks[item["key"]] = {"folder": name, "company": item["company"], "title": item["title"],
                          "saved": day, "draft": "pending", "note": ""}
    return name, True


def record_verdict(state, item, verdict, reason, day):
    state["verdicts"].append({"verdict": verdict, "key": item["key"], "company": item["company"],
                              "title": item["title"], "reason": reason, "date": day})


# ---------------------------------------------------------------- applying a reply

def find_digest(reply, state):
    for mid in [reply.get("in_reply_to", "")] + (reply.get("references", "") or "").split():
        if mid and mid in state["digests"]:
            return state["digests"][mid]
    return None


def apply_reply(reply, state, day):
    """Applies one reply's verdicts to the digest it answers. Returns the lines for the digest email."""
    digest = find_digest(reply, state)
    if digest is None:
        return ["A reply did not answer a digest this finder sent, so it was ignored."]
    lines = []
    verdicts = parse_verdicts(reply_part(reply["text"]))
    if not verdicts:
        return ["A reply had no picks in it (for example \"1 yes, 3 no too senior\"), so nothing changed."]
    for v in verdicts:
        item = next((r for r in digest["shown"] if r["n"] == v["n"]), None)
        if item is None:
            lines.append(f"Item {v['n']} is not in the digest it answers, so it was ignored.")
            continue
        label = f"{item['n']}. {item['title']}, {item['company']}"
        if v["verdict"] == "yes":
            folder, created = save_pick(item, state, digest["date"])
            record_verdict(state, item, "yes", v["reason"], day)
            lines.append(f"{label}: yes, saved as jobs/{folder}"
                         + ("; a draft cv.yaml and PDF will be made." if created else " (already saved)."))
        elif v["verdict"] == "no":
            record_verdict(state, item, "no", v["reason"], day)
            lines.append(f"{label}: no" + (f", because {v['reason']}" if v["reason"] else "") + ", noted.")
        else:
            lines.append(f"{label}: skipped.")
    return lines


APP_DIGEST_PREFIX = "app-digest-"


def app_digest_id(day):
    """The key an in-app digest is kept under in state["digests"]: there is no mail Message-ID for it."""
    return f"{APP_DIGEST_PREFIX}{day}"


def apply_chat_reply(text, state, day):
    """Applies picks typed in the chat ("1 yes, 3 no too senior") to the newest in-app digest.
    Returns the lines to show the person."""
    newest = [mid for mid in state["digests"] if mid.startswith(APP_DIGEST_PREFIX)]
    if not newest:
        return ["There is no in-app digest yet, so nothing changed."]
    latest = max(newest, key=lambda m: state["digests"][m]["date"])
    return apply_reply({"text": text, "in_reply_to": latest, "references": ""}, state, day)


def process_replies(mailbox, state, day):
    """Reads the alerts inbox for new replies and applies them. Returns the lines for the digest email."""
    replies = mailbox.fetch_replies(state["replies"]["last_uid"])
    lines = []
    for reply in replies:
        # Alert mail is never an answer: a +tag forward, or a hand-forward from the digest address.
        if not reply.get("tagged_to") and not reply.get("alert"):
            lines.extend(apply_reply(reply, state, day))
        state["replies"]["last_uid"] = max(state["replies"]["last_uid"], reply["uid"])
    return lines


# ---------------------------------------------------------------- drafts

DRAFT_PROMPT = """You are drafting one tailored resume for <<NAME>>, in RenderCV YAML, for one job posting.
Every rule below is binding.

- Use only facts from the career context and the timeline files below. Do not invent experience, metrics, dates, titles, companies, schools or achievements.
- Choose the bullets that best fit the posting. You may rephrase for framing and tone. Do not write new achievements.
- Keep dates, titles, company names and institution names exactly as the source files give them.
- Use the positioning in the career context to frame the summary and the skills toward this posting.
- Do not use em dashes (the Unicode character U+2014). Use commas, colons, parentheses or a regular hyphen.
- Output only the YAML document, starting with the line "cv:". No prose and no code fences.
- Keep the master resume's structure and keys exactly (it is the format example).

MASTER RESUME (format example)
<<MASTER>>

CAREER CONTEXT
<<CONTEXT>>

TIMELINE FILES
<<TIMELINE>>

JOB POSTING (saved in jobs/<<FOLDER>>/)
<<POSTING>>
"""


def build_draft_prompt(folder):
    name = F.load_json(F.SETTINGS_PATH)["name"]
    with open(os.path.join(F.PERSON_DIR, "cv.yaml"), encoding="utf-8") as f:
        master = f.read()
    with open(os.path.join(F.PERSON_DIR, "context", "career_context.md"), encoding="utf-8") as f:
        context = f.read()
    timeline = []
    for path in sorted(glob.glob(os.path.join(F.PERSON_DIR, "timeline", "*.yaml"))):
        with open(path, encoding="utf-8") as f:
            timeline.append(f"=== {os.path.basename(path)} ===\n{f.read()}")
    with open(os.path.join(JOBS_DIR, folder, f"{folder}.md"), encoding="utf-8") as f:
        posting = f.read()
    return (DRAFT_PROMPT.replace("<<NAME>>", name).replace("<<MASTER>>", master).replace("<<CONTEXT>>", context)
            .replace("<<TIMELINE>>", "\n\n".join(timeline)).replace("<<FOLDER>>", folder)
            .replace("<<POSTING>>", posting[:POSTING_CHARS]))


def clean_yaml(text):
    text = (text or "").strip()
    text = re.sub(r"^```[a-zA-Z]*\s*\n", "", text)
    text = re.sub(r"\n```\s*$", "", text)
    return text.replace("—", " - ").strip() + "\n"


def draft_cv(folder):
    envelope = F.claude_call(build_draft_prompt(folder), timeout=900)
    text = clean_yaml(envelope.get("result", ""))
    if not re.search(r"(?m)^cv:\s*$", text):
        raise RuntimeError("the draft was not a RenderCV document")
    with open(os.path.join(JOBS_DIR, folder, "cv.yaml"), "w", encoding="utf-8") as f:
        f.write(text)


def render_pdf(folder):
    proc = subprocess.run(["make", "pdf-tailored", f"PERSON={F.PERSON}", f"JOB={folder}"], cwd=F.ROOT,
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise RuntimeError("the PDF did not render: " + (proc.stderr or proc.stdout).strip()[-200:])
    if not glob.glob(os.path.join(JOBS_DIR, folder, "*_CV.pdf")):
        raise RuntimeError("no PDF was written")


def draft_pending(state, cap, day):
    """Drafts up to cap pending picks, oldest first. Returns lines for the digest email."""
    picks = state["picks"]
    pending = sorted((k for k, p in picks.items() if p["draft"] == "pending"),
                     key=lambda k: (picks[k]["saved"], picks[k]["folder"]))
    lines = []
    for key in pending[:cap]:
        folder = picks[key]["folder"]
        try:
            draft_cv(folder)
            render_pdf(folder)
            picks[key].update(draft="drafted", note=f"drafted {day}")
            lines.append(f"jobs/{folder}: draft cv.yaml and PDF made, not committed.")
        except Exception as exc:  # the pick stays saved; the digest says why the draft is missing
            note = " ".join(f"{type(exc).__name__}: {exc}".split())[:200]
            picks[key].update(draft="failed", note=note)
            lines.append(f"jobs/{folder}: draft failed ({note}).")
    waiting = [k for k in pending[cap:]]
    if waiting:
        lines.append(f"{len(waiting)} more picks wait for a draft on the next run (cap {cap} a morning).")
    return lines


def draft_status_lines(state):
    """Picks whose draft is not done, for the digest's review list."""
    out = []
    for p in state["picks"].values():
        if p["draft"] == "failed":
            out.append(f"jobs/{p['folder']}: draft failed ({p['note']}).")
        elif p["draft"] == "pending":
            out.append(f"jobs/{p['folder']}: draft waiting.")
    return out


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text", help='the picks, as typed in the chat, for example "1 yes, 3 no too senior"')
    ap.add_argument("--person", help="the folder in people/ to use (default: the only one)")
    args = ap.parse_args(argv)
    start_person(args.person)
    state = load_state()
    lines = apply_chat_reply(args.text, state, dt.date.today().isoformat())
    save_state(state)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
