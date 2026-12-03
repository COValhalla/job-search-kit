# Daily job finder

Collects open jobs from company boards, public feeds and optional job alerts, drops the ones that fail
the free rules, scores the rest with Claude Code, and writes a ranked digest for each person in
`people/`. Each person chooses how the digest reaches them:

- **email**: the digest is emailed to the person's own address. Replies such as "1 yes, 3 no too senior"
  are read on the next run.
- **app**: the digest is written to `people/<name>/out/digest-<date>.md` and shown in the Claude app.
  Picks are typed into the chat and applied with `finder/picks.py`.

A yes saves the job and drafts a resume for it; a no reason helps the next scoring.

Everything about one person is in their folder, `people/<name>/`: `settings.json` (search rules, scorer
target, how the digest arrives), `watch_list.json` (employer boards), `context/`, `timeline/`, `cv.yaml`,
`jobs/`, and the uncommitted `state/` and `out/`. The finder code is shared.

## Setting it up

Setup is done in the chat (see `setup/SET-ME-UP.md`). The steps below are what the chat runs.

### Email digests only: the alerts inbox

1. Make a new Gmail account for the job finder only. Do not reuse a personal account: an app password
   opens the whole account.
2. On that account, turn on 2-Step Verification, then create an app password (Google Account >
   Security > App passwords).
3. Run:

       python3 finder/setup_mail.py --address <that address>

   macOS shows its own dialog: type the app password there. Nothing shows as you type, and the password
   is never in a file, a command or a log. The script then checks that the inbox answers. It sends
   nothing. If Gmail refuses, or the password is not 16 letters, it says so: make a new app password and
   run the script again.

### Optional: Adzuna, a US job search source

Adzuna searches US postings for the keyword queries in `people/<name>/settings.json` (`adzuna`). Its app
ID and key go in the macOS keychain:

    python3 finder/setup_adzuna.py

macOS asks for the app ID, then for the app key. The script makes one test search and says whether Adzuna
accepted them. If Adzuna is refused, the other sources still run, and the digest names Adzuna among the
sources that failed.

### The morning run (optional)

    python3 finder/schedule.py install

Runs the daily digest at 6:30 AM for every person, or on the first wake after it. `print` shows the launch
agent file without changing anything; `remove` undoes it.

## Run it

From the project root:

    python3 finder/daily.py --no-send --person <name>  # the digest, printed; sends nothing, reads no replies,
                                                       # saves no picks or seen postings
    python3 finder/daily.py --person <name>            # the real run for one person
    python3 finder/daily.py                            # the real run for every person in people/, in turn
    python3 finder/finder.py --rules-only --person <name>  # fetch and rules only; no scoring, no state change

The daily run, for each person in turn:

1. Email people: reads new replies from the alerts inbox and applies them. App people: nothing is read.
2. Fetches postings, applies the rules, scores the new ones with Claude Code (at most 100 per batch),
   opens the link of each job about to be shown (see below), and writes `out/digest-<date>.md`.
3. Drafts up to `max_drafts_per_run` pending yes picks (3 in the sample settings).
4. Email people: emails the digest to `mail.digest_to`, with the person's name in the subject. If the run
   fails, it emails one line saying what failed. App people: the same line is written into the digest file
   when no digest was written earlier that day; an earlier digest that day is kept as it was.

A failure for one person does not stop the others. Two email people cannot share a `mail.digest_to`: the
run sends neither digest until one address is changed, because both would read the same replies.

A second run the same day scores only postings not yet seen.

## Replies and picks

- `1 yes` saves the posting as `people/<name>/jobs/<company>_<role>/<company>_<role>.md`, with an
  `evaluation.md`, and queues a draft.
- A draft is `cv.yaml` plus `<Name>_CV.pdf` in that folder, built only from the person's `context/` and
  `timeline/` with `make pdf-tailored PERSON=<name> JOB=<job>`. Drafts stay uncommitted for review.
- `3 no too senior` is recorded with its reason; the scorer reads the last 40 verdicts.
- Email: only replies to a digest this finder sent are read, and the quoted digest below a reply is
  ignored. A reply is applied only in the run of the person whose address sent it.
- App: the picks typed in the chat are applied to the newest in-app digest:

      python3 finder/picks.py "1 yes, 3 no too senior" --person <name>

## Files

- `finder.py`: fetch, rules, scoring, the link check and the digest.
- `daily.py`: the daily run for every person, the digest mode of each, and the failure line.
- `mail.py`: SMTP to send, IMAP to read replies; the app password is read from the keychain.
- `picks.py`: replies, in-app picks, job folders and drafts.
- `alerts.py`: job alert mail (Tech Jobs for Good and LinkedIn), its routing, and the employer boards it names.
- `setup_mail.py`, `setup_adzuna.py`, `schedule.py`: setup steps and the morning run, as above.
- `people/<name>/settings.json`: name, scorer target, rules, sources, `digest_by` (`"email"` or `"app"`),
  `mail.digest_to` (email only), `mail.alert_tag`, `max_drafts_per_run`.
- `people/<name>/watch_list.json`: employer boards.
- `people/<name>/state/` (not committed): seen jobs, picks, digests, verdicts, the last reply read.
- `people/<name>/out/` (not committed): digests written in the app.

## The rules (`people/<name>/settings.json`, `rules`)

- `title_patterns`: the target titles. `level_exclude` drops titles at other levels; `level_label` names
  the kept levels in the drop reason.
- `alert_title_level`: `"skip"` lets a job from an alert skip the title and level rules, so the place rule
  alone decides it. Absent or any other value applies them as usual.
- `home_state`: a remote posting counts as Remote US when it is open to someone in this state. A remote
  posting limited to other states is dropped. A US region (for example "US West Coast") counts when it
  includes the home state; the states of a region are listed in `REGION_STATES` in `finder.py`.
- `commute_in_area` and `commute_out_of_area`: places for hybrid or on-site postings.
  `commute_address_check` lists places kept and marked when only the city is given; when the posting gives
  an address, the scorer checks it against `commute_boundary` and drops an office on the outside of it.
- `pay_floor`: the top of the listed range must reach it. Below it, the scorer decides whether the company
  is clearly mission-driven; if so the job is kept and marked. Null means no floor yet: every posting
  passes, and a posting that lists a salary gets no pay flag.
- `scorer.target`: the target-roles paragraph of the scorer's prompt.

The scorer reads the person's `context/career_context.md`, `timeline/*.yaml` and recent verdicts, and
returns a score from 1 to 5 with a reason, gaps and a product-direction flag. The digest shows the top 10
jobs scored 3 or more, ranked by score plus the size change and the product-direction half point.

## Links that no longer open

A board's job list can still list a job whose page is gone. So before a job is shown, the finder opens its
link once, the way a click would, following redirects, in rank order, and only as many as it takes to fill
the digest.

- The page answers 404 or 410: the job is left out and the next one by rank takes its place. The digest
  names it at the bottom, under "Left out because the posting page no longer opens", and it is recorded as
  seen.
- A Greenhouse job link that sends you to a page that is not that job (a closed job opens the company's
  careers page) is left out the same way.
- The site refuses the check or does not answer (Adzuna answers 403 to the finder, for example): the job is
  shown, and its Link line says the finder could not check that it opens.
- LinkedIn and Tech Jobs for Good job pages are never requested, so their links are shown unchecked. A Tech
  Jobs for Good job scored from an employer board shows the board's link, which is checked.

## Company size (`settings.json`, `size`)

With a `size` block the scorer estimates each company's employee count from the posting and the company's
name, and the rank changes by band:

- Up to `small_max` employees is small: the rank adds `small_bonus`.
- More than `very_large_min` employees is very large: the rank takes off `very_large_penalty`.
- Between them is mid; a company with no count is unknown: no change.
- `known` is the person's own list, company name to employee count. A company on it uses that count instead
  of the estimate. Matching ignores case.

Each digest item then has a Size line, for example "Size: about 500 employees, mid, scorer's estimate." The
block also drops "a smaller company" from the scorer's one-point bonus, so size counts once, in the rank. A
folder without a `size` block keeps the prompt, rank and digest it had.

## The stack (`settings.json`, `stack`)

Free code scans each posting's full text for the words in `stack.prefer` and `stack.against`. Each digest
item and each scoring call gets a "Stack:" line. A posting whose main language is one of `stack.against`
(by its mentions) has its score lowered by `stack.against_penalty` (one point, never below 1). The
preferred terms are read and shown; they add no points yet.

## Job alerts (`sources.tech_jobs_for_good`, `sources.linkedin_alerts`)

Job alert mail reaches the alerts inbox by a hand-forward or an automatic forward. Two kinds are read,
each turned on by its own setting. The INBOX and Spam folders are read, read only: nothing is marked read or
moved. Mail is recognised by its sender, or by a quoted "From: ..." line in a hand-forward:
`@techjobsforgood.com` for Tech Jobs for Good, `jobalerts-noreply@linkedin.com` for LinkedIn.

### Whose run reads an alert

- Mail sent to a person's `+tag` (`mail.alert_tag`, for example `+yourname`) is read only in that person's
  run, for both kinds.
- Untagged mail that a person's digest address forwarded by hand is read only in that person's run.
- Any other untagged mail is read in every run whose person turned on that kind.
- A person whose settings do not turn a kind on never reads it.
- A forwarded alert from a person's digest address is never read as a reply.

### LinkedIn alerts

- Each job block in the alert (title, job link, then "Company · Location") becomes one job, labelled
  "LinkedIn alert". Its link is `linkedin.com/jobs/view/<id>/`, with the tracking part dropped. The sent date
  is the forward's own date line, or the message's date. LinkedIn gives no pay.
- The job page is only linked. It is never requested.

### Tech Jobs for Good alerts

- Each job line in the alert becomes a job. Its link is decoded locally to the Tech Jobs for Good job page,
  which is not requested.
- Each employer named is looked up once on the public Greenhouse, Lever and Ashby job lists, at most three
  requests, stopping at the first board found. The result is kept in `people/<name>/state/alerts.json`, so
  an employer is not asked again.
- A job whose title matches a posting on that board is scored from the board's posting. Otherwise it is
  scored from the alert's own line, and the digest says "Scored from the alert only".
- A mail is marked done only after its digest is sent, so a run that fails reads it again. A failed read adds
  one line to the digest and does not stop the run.
- Name matching is a guess: a company whose name and board slug differ is not found, and a wrong board can
  match. The digest names each followed board once, so a wrong match can be removed from
  `people/<name>/state/alerts.json`.

## Tests

    make test

Runs every test module. The tests stand in for the mailbox, the keychain, the password dialog, the scorer and
the network: none opens a dialog, reads a real keychain, or calls Claude. The fixtures are saved API responses
in `finder/fixtures/`, and the sample person is in `finder/fixtures/sample_person/` (invented details).

## Not built yet

- Workable (no confirmed board address).
- A run while the Mac is asleep: launchd runs the job on the first wake; a lid-closed Mac on battery is not
  verified.
- The free rules treat every place in `commute_address_check` alike; the scorer checks the address.
