# Job search kit

A kit for building your own resume system and job search automation, with Claude doing the work.

Each person gets their own folder under `people/`, holding their career history, their search settings and
their resumes. A daily job finder reads job postings, scores them against your settings, and sends you a
digest, by email or in the Claude app. You pick the jobs you want; Claude drafts a tailored resume for
each one. Nothing in your folder leaves your Mac unless you send it.

## What you need

- A Mac, with the Claude app, signed in to your Claude plan. Setup installs the rest: the `claude`
  command, `uv`, Python 3.12 and the resume renderer.
- For email digests only: a Gmail address made for the job finder, with a Google app password.

## Getting started

1. In the Claude app, type **Set me up from** and this project's link:
   `https://github.com/COValhalla/job-search-kit`
2. Claude reads this README, makes your own copy of the project in your home folder, and installs the
   tools it needs. The steps are in `setup/SET-ME-UP.md`, Step 0. The plain guide for you is
   `setup/GUIDE.md`.
3. Claude then asks you about your resume and your job search, one step at a time.
4. Once your folder is set up, check it any time:

       python3 setup/check_person.py <your-folder-name>

## Everyday commands

| Command | What it does |
|---------|--------------|
| `make pdf PERSON=<name>` | Renders your master resume to a PDF |
| `make pdf-tailored PERSON=<name> JOB=<job>` | Renders the resume for one job |
| `python3 finder/daily.py --no-send --person <name>` | Shows a practice digest, sends nothing |
| `python3 finder/daily.py --person <name>` | Runs the digest now (email or app, as you chose) |
| `python3 finder/picks.py "1 yes, 3 no too senior" --person <name>` | Applies picks typed in the chat |
| `python3 finder/schedule.py install` | Runs the morning digest at 6:30 AM (asked first) |
| `make update` | Brings the shared project up to date; your folder is not changed |
| `make test` | Runs every test; none opens a dialog, touches a keychain or calls the scorer |
| `make privacy` | Checks the shared project for personal details before it is shared |

## Layout

```
job-search-kit/
├── AGENTS.md                 <- Shared rules for Claude: how a resume is tailored
├── Makefile                  <- make pdf, make test, make privacy, make update
├── finder/                   <- The daily job finder: sources, rules, scoring, digests, replies
├── setup/                    <- Setup playbook, guide, presets, the folder check, update and privacy checks
└── people/                   <- One folder per person; not part of the shared project (git ignores it)
    └── <name>/
        ├── settings.json     <- Search settings: titles, levels, pay, places, how the digest arrives
        ├── watch_list.json   <- Employer job boards to read
        ├── rules.md          <- Your own rules: which parts of your background lead
        ├── context/          <- Your career history and static facts
        ├── timeline/         <- One YAML per role, with every bullet
        ├── cv.yaml           <- Your master resume
        ├── jobs/             <- One folder per job: posting, evaluation, tailored resume and PDF
        ├── state/            <- Seen jobs, verdicts and picks (not shared)
        └── out/              <- Digests written in the app (not shared)
```

## Privacy

- Your folder under `people/` is ignored by git, so it cannot be committed by accident.
- Passwords and keys are typed into a macOS dialog and saved to your login keychain. They never go into a
  file in the project, a command line or a log.
- The scorer reads the postings and your settings through your own Claude plan.

## Updates

`make update` (or ask Claude to "update my system") fetches the shared project's latest version and
fast-forwards your copy. It refuses if you edited a shared file by hand, and it checks that your folder
under `people/` is unchanged afterwards.

## Finder details

How the finder reads sources, applies the rules, scores jobs and handles replies is in
`finder/README.md`.
