#!/usr/bin/env python3
"""Checks one person's folder during setup and says, in plain words, what is still to do.

Run from the project root:
    python3 setup/check_person.py <name>

Prints "All set." when every check passes, otherwise one line per thing still to do, and exits 1.
Standard library only. The checks follow setup/SET-ME-UP.md: the settings the finder needs to run
(step 4) and the files the master resume needs (steps 2, 3 and 5). It reads only the folder named.
A digest set to arrive in the app (digest_by "app") needs no email address.
"""

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PEOPLE_DIR = os.path.join(ROOT, "people")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PLACEHOLDER = "Placeholder"
DEFAULT_NAME = "Your Name"


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def settings_problems(settings):
    """What the finder needs in settings.json before a run. Blank or null values are reported."""
    problems = []
    if not str(settings.get("name", "")).strip():
        problems.append("the person's name (settings: name)")
    mode = settings.get("digest_by", "email")
    if mode not in ("email", "app"):
        problems.append("how the digest arrives: email or app (settings: digest_by)")
    elif mode == "email":
        digest_to = str(settings.get("mail", {}).get("digest_to", "")).strip()
        if not EMAIL_RE.match(digest_to):
            problems.append("the address the digest goes to (settings: mail.digest_to)")
    if not str(settings.get("scorer", {}).get("target", "")).strip():
        problems.append("the target roles for scoring (settings: scorer.target)")
    rules = settings.get("rules", {})
    if not rules.get("title_patterns"):
        problems.append("the job titles to look for (settings: rules.title_patterns)")
    pay = rules.get("pay_floor")
    if not isinstance(pay, (int, float)) or isinstance(pay, bool) or pay <= 0:
        problems.append("the lowest yearly pay to consider, as a number (settings: rules.pay_floor)")
    home = rules.get("home_state", {})
    if not str(home.get("name", "")).strip() or not re.fullmatch(r"[A-Z]{2}", str(home.get("abbr", ""))):
        problems.append("the state the person lives in, with its two-letter code (settings: rules.home_state)")
    for key in ("commute_in_area", "commute_out_of_area", "commute_address_check"):
        if not isinstance(rules.get(key), list):
            problems.append(f"the places list (settings: rules.{key}); an empty list is fine")
    boundary = rules.get("commute_boundary", {})
    if rules.get("commute_address_check") and not all(
            str(boundary.get(k, "")).strip() for k in ("inside", "outside")):
        problems.append("the two sides of the commute boundary, in words, such as north and south of "
                        "a street (settings: rules.commute_boundary)")
    sources = settings.get("sources", {})
    for key in ("boards", "remotive", "remoteok", "hn"):
        if not isinstance(sources.get(key), bool):
            problems.append(f"whether to read {key} (settings: sources.{key}, true or false)")
    stack = settings.get("stack", {})
    for key in ("prefer", "against"):
        if not isinstance(stack.get(key), list):
            problems.append(f"the stack list (settings: stack.{key}); an empty list is fine")
    return problems


def problems(person_dir):
    """Every thing still to do in one person's folder, in the order the steps need them."""
    todo = []
    if not os.path.isfile(os.path.join(person_dir, "SETUP.md")):
        todo.append("the progress list SETUP.md (step 1)")
    if not os.path.isfile(os.path.join(person_dir, "context", "career_context.md")):
        todo.append("the career context context/career_context.md (step 2)")
    timeline = os.path.join(person_dir, "timeline")
    role_files = [n for n in os.listdir(timeline) if n.endswith(".yaml")] if os.path.isdir(timeline) else []
    if not role_files:
        todo.append("one timeline file per role in timeline/ (step 2)")

    settings_path = os.path.join(person_dir, "settings.json")
    if not os.path.isfile(settings_path):
        todo.append("settings.json, the search settings (step 4)")
    else:
        try:
            todo += settings_problems(_load(settings_path))
        except (OSError, ValueError) as exc:
            todo.append(f"settings.json could not be read ({type(exc).__name__})")
    watch_path = os.path.join(person_dir, "watch_list.json")
    if not os.path.isfile(watch_path):
        todo.append("watch_list.json, the job boards to read (step 4)")
    if not os.path.isfile(os.path.join(person_dir, "rules.md")):
        todo.append("rules.md, the person's own rules (step 4)")

    cv_path = os.path.join(person_dir, "cv.yaml")
    if not os.path.isfile(cv_path):
        todo.append("cv.yaml, the master resume (step 5)")
    else:
        with open(cv_path, encoding="utf-8") as f:
            text = f.read()
        if PLACEHOLDER in text or DEFAULT_NAME in text:
            todo.append("cv.yaml still has placeholder text from the starter (step 5)")
    return todo


def main(argv):
    if len(argv) != 1 or not argv[0].strip() or "/" in argv[0]:
        print("Usage: python3 setup/check_person.py <name>   (the folder name in people/)", file=sys.stderr)
        return 2
    person_dir = os.path.join(PEOPLE_DIR, argv[0])
    if not os.path.isdir(person_dir):
        print(f"There is no folder people/{argv[0]}/ yet. Start it with step 1 of setup/SET-ME-UP.md.")
        return 1
    todo = problems(person_dir)
    if not todo:
        print("All set.")
        return 0
    print("Still to do:")
    for item in todo:
        print(f"- {item}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
