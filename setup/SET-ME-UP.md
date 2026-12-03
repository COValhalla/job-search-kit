# Set up a person's folder

This is the playbook Claude follows when the person asks to be set up: "Set me up from <link>" with
no copy on the Mac yet (Step 0 first), "Set me up" or "Set up a folder for <name>" in a copy already
made, or "where was I" for a folder already started. Claude does the work. The person answers
questions, reads what Claude drafts, and either reads the digest in the app or replies to the digest
email. They never need Terminal or a password typed into the chat.

Name the person in the first line of every reply, for example "Setting up the folder for
first-last." Work only in that person's folder, `people/<slug>/`.

## Rules for this playbook

1. Work only in `people/<slug>/`. Read the shared rules in `AGENTS.md` first.
2. Never print or ask for a password, an app key or a keychain value. The person types a password only
   into the macOS dialog that `finder/setup_mail.py` or `finder/setup_adzuna.py` opens.
3. Never send an email yourself. Only the first run in step 6 and the daily run send email, and only to
   the address the person typed and confirmed.
4. Use only facts from the person's own resume or LinkedIn PDF and what they confirm. Mark anything
   unconfirmed. Never invent a job, date, title, number, skill or company (`AGENTS.md`, rules 1 to 4).
5. Say what you are doing in one plain sentence before each command. Do not use em dashes.
6. Scoring uses the Claude plan of the person's own Claude account. Before step 6, tell the person once
   that the first run scores every posting that passes the free rules, and that this uses their plan's
   allowance.

## Progress

The folder's `SETUP.md` is the progress list. Tick a step only when it is done. When setup starts again,
read `SETUP.md` and carry on at the first step not ticked. Note each answer the person gives in its
Notes section, with the date.

## Step 0: Make the copy and install the tools

Run this only when the person gives the project's link and there is no copy on this Mac yet. Otherwise
go to Step 1. Say in one plain sentence what each command does before you run it.

1. Check Apple's developer tools, which hold `git` and the Python that the finder and the morning run use.
   Run `xcode-select -p`. If it prints a folder, go on. If it fails, run `xcode-select --install`, tell the
   person that a macOS window will ask them to install the Command Line Tools, that it takes a few minutes,
   and to say when it is done. Claude cannot accept that window for them. Check again after they say it is
   done, and do not go on until `xcode-select -p` prints a folder.
2. Make the copy in the person's home folder, from the shared project's address:

       git clone https://github.com/COValhalla/job-search-kit.git ~/job-search-kit

   Work in that folder from here on. Do not use GitHub's "Use this template" button: that copy is linked to
   its own repository, not the shared project, so `make update` refuses it.
3. Install `uv`, the Python installer, if `uv --version` finds nothing:

       curl -LsSf https://astral.sh/uv/install.sh | sh

4. Install Python 3.12 and the project's packages, with RenderCV, in a folder the project keeps:

       cd ~/job-search-kit
       uv python install 3.12
       uv venv --python 3.12 .venv
       uv pip install -r requirements.txt

5. Check the Claude command line, which the finder uses to score jobs. If `command -v claude` finds
   nothing, ask the person to install Claude Code from Anthropic's setup instructions and to sign in with
   the account they use in the Claude app. Claude cannot sign in for them. Check again after they say
   it is done.
6. Check the tools: `.venv/bin/rendercv --help` and `claude --version` both answer. Then tell the person
   the tools are ready, and tick nothing yet: the progress list is made in Step 1.

## Step 1: Start the folder

Ask for the person's name. Propose a folder name in lowercase with hyphens, for example `first-last`,
and confirm it. Then run:

    mkdir -p people/<slug>/source people/<slug>/context people/<slug>/timeline people/<slug>/jobs
    cp setup/starter/SETUP.md setup/starter/rules.md people/<slug>/
    cp setup/starter/timeline/README.md people/<slug>/timeline/
    cp setup/starter/cv.yaml people/<slug>/

Ask the person to attach their resume (PDF) or LinkedIn profile saved as a PDF in the chat. Save it as
`people/<slug>/source/`. Files there are never committed. Tick step 1.

## Step 2: Draft the career context and the timeline

From the PDF only, write:

- `people/<slug>/context/career_context.md`: the history in order, the goals the person states, and a
  short quick-reference section. Mark it "draft, not yet confirmed".
- one YAML file per role in `people/<slug>/timeline/`, named `<employer>_<role>_<start year>.yaml`, in
  the format of `timeline/README.md`. Keep `confirmed: false` in each.

If a section is missing from the PDF, leave it empty and ask in step 3. Tick step 2.

## Step 3: Confirm every job

Go one job at a time, most recent first. For each, list the employer, title, dates, location and each
bullet in plain words, and ask: "Is this right? Anything to change or add?" Apply the answer, then set
`confirmed: true` in that file. Record each confirmed file in `SETUP.md`. Only confirmed files feed the
resume. Tick step 3 when every role is confirmed.

## Step 4: Search settings

Ask these, one at a time, in this order:

1. Which job list to start from: "software and product engineering" (the software-engineer preset) or
   "public health" (the public-health preset). Ask the person to choose; do not assume.
2. How the digest arrives: "by email" or "in the app".
   - In the app: no email is sent. The digest is a file the chat shows, and picks are typed in the chat.
   - By email: the digest comes from a Gmail address the person creates for the job finder. Ask them to
     create it, turn on 2-step verification, and make a Google app password for it. Then run
     `python3 finder/setup_mail.py --address <that address>`. The password is typed into the dialog it
     opens, never into the chat. The script checks the inbox and sends nothing.
3. The email address the digest goes to (email only). Ask the person to type it, then type it back and
   confirm.
4. The job titles. Offer the title list in the chosen preset's `rules.title_patterns`. Ask which to keep and
   whether to add any.
5. The levels. Offer the chosen preset's `rules.level_exclude`, the levels it drops (for example staff,
   principal, manager, junior and intern for the software list; director, head of and coordinator for
   public health). Ask whether that is right.
6. Software list only: the preferred stack and the penalty. The preset prefers Python, FastAPI, Flask,
   Django, Google Cloud and Cloud Run, and lowers a score by 1 when a posting's Node.js or TypeScript
   mentions outnumber those. Ask whether to keep that.
7. Software list only: the scorer's target sentence, which tells the scorer which roles fit. Read it to the
   person and ask whether it fits, and change it if not.
8. The lowest yearly pay to consider, as a number. This is required.
9. The state the person lives in, with its two-letter code. This is required; it decides which remote
   jobs count as open to them.
10. Places for hybrid or on-site work: the cities they would commute to. If they want remote work only,
    leave both lists empty.
11. Employer job boards. The preset's list is empty. Ask whether to add any. Before adding one, check
    that its public board answers.
12. Whether to use Adzuna, a job search API. It needs an app ID and key, typed into a dialog by
    `python3 finder/setup_adzuna.py`. Skip it unless the person wants it.

Then write the files for the list the person chose:

    cp setup/presets/software-engineer.settings.json people/<slug>/settings.json
    cp setup/presets/software-engineer.watch_list.json people/<slug>/watch_list.json

or, for public health:

    cp setup/presets/public-health.settings.json people/<slug>/settings.json
    cp setup/presets/public-health.watch_list.json people/<slug>/watch_list.json

Edit `people/<slug>/settings.json` with the answers: `name`, `digest_by` (`"email"` or `"app"`),
`mail.digest_to` (email only), `rules.pay_floor`, `rules.home_state`, the places lists and any titles or
levels changed. Put the person's own rules in `people/<slug>/rules.md`: the kind of role each part of the
background should lead with, and any fact correction they gave. Then check:

    python3 setup/check_person.py <slug>

Fix every line it lists except the resume, which is step 5, asking the person for each answer. Read the
settings back to the person in plain words and ask them to confirm. Tick step 4.

## Step 5: Master resume

From the confirmed timeline files only, write `people/<slug>/cv.yaml` in RenderCV format, replacing the
placeholder text of the starter. Select bullets; do not write new ones (`AGENTS.md`, step 4). Keep the
header to the person's name, location, email and any profile links they gave.

Render it. If `.venv` is missing, first run `uv venv --python 3.12` and `uv pip install -r requirements.txt`
from the project root. Then:

    .venv/bin/rendercv render "people/<slug>/cv.yaml"

The PDF is written under `people/<slug>/rendercv_output/`. Open it for the person and ask what to change,
in plain words. Edit `cv.yaml` for each change, render again, and show the result. When they approve it,
tick step 5.

## Step 6: First digest and the first reply

Once step 4 is done and `check_person.py` lists nothing:

1. Show a practice digest in the chat, without sending anything:

       python3 finder/daily.py --no-send --person <slug>

   Explain the numbers in the digest in plain words.
2. Ask the person to confirm that they want the first real digest now. Then run:

       python3 finder/daily.py --person <slug>

   For an email digest this sends it to the confirmed address and reads any replies. For an app digest it
   writes `out/digest-<date>.md` and shows it in the chat. Tell the person how to answer: "1 yes" for a
   job they want, or "3 no too junior" with a reason. For an app digest, the answer goes to
   `python3 finder/picks.py "<the answer>" --person <slug>`.
3. Tick step 6.

## Step 7: The morning run (optional, asked first)

The morning run reads every folder in `people/` at 6:30 AM and sends each email digest, or writes each
app digest. Ask whether the person wants it. If they say yes, run:

    python3 finder/schedule.py install

If they say no, or later, say that the digest can be run by hand with `python3 finder/daily.py`. To check
or remove the morning run: `python3 finder/schedule.py print` shows it, and `python3 finder/schedule.py
remove` removes it. Tick step 7.

## When the person comes back

Read `SETUP.md`. If every step is ticked, say the folder is set up and show the daily routine from
`setup/GUIDE.md`. Otherwise start at the first step not ticked, and say which one it is.

## Updating the project

When the person says "update my system", run `python3 setup/update.py`. It brings the shared files up
to date and says whether the person's folder under `people/` is unchanged. Nothing in `people/` is
touched. If it says the shared files were changed by hand, change nothing and tell the person.
