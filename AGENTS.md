# Agent Instructions - Resume Tailoring Workflow

> This file tells AI agents **how** to use the career context architecture.
> Load this when starting a resume tailoring task.

## Architecture Overview

Everything about one person lives in their own folder, `people/<name>/`. The finder code, the
render steps and these general rules are shared by everyone in `people/`.

```
job-search-kit/
├── AGENTS.md                <- These shared rules
├── Makefile                 <- make pdf / make pdf-tailored, for one person at a time
├── finder/                  <- The daily job finder (shared code and tests)
│
└── people/
    └── <name>/              <- One person's folder
        ├── rules.md         <- That person's own rules: positioning, corrections, search notes
        ├── settings.json    <- Finder search settings: titles, levels, pay, place, digest address
        ├── watch_list.json  <- Company job boards the finder reads for them
        ├── context/
        │   ├── career_context.md  <- Full history + goals + positioning (Markdown)
        │   └── profiles.yaml      <- Static immutable facts
        ├── timeline/        <- One YAML per role - OVERFILLED with every bullet
        ├── cv.yaml          <- The curated master resume (RenderCV format - current version)
        ├── jobs/            <- One folder per opportunity; everything for a job lives here
        │   └── <company>_<role>/
        │       ├── <company>_<role>.md   <- The job posting
        │       ├── cv.yaml               <- The tailored resume (RenderCV format)
        │       ├── evaluation.md         <- Optional notes: fit evaluation, cover letter, research
        │       ├── <Name>_CV.pdf         <- The rendered PDF, kept on this Mac (not committed)
        │       └── output/               <- Render previews (Typst, Markdown, HTML, page images), gitignored
        ├── state/           <- Finder state: seen jobs, verdicts, picks (gitignored)
        └── out/             <- Finder digests (gitignored)
```

Setting up a new person's folder, with the steps and the guide for that person, is in `setup/`:
`setup/SET-ME-UP.md` is the playbook Claude follows, `setup/GUIDE.md` is the plain guide for the
person, `setup/starter/` is the blank folder, and `setup/presets/` holds the search settings and boards
for software and product engineering and for public health.

Every path below is inside the folder of the person the task is for, `people/<name>/`. Read and
write only that folder. There is no top-level `output/` folder. Every file made for a job,
including its PDF, goes inside that job's own `people/<name>/jobs/<company>_<role>/` folder.

## How to Tailor a Resume for a Job

### Step 1: Load Context
Load the following into your context:
1. `AGENTS.md` (this file — for workflow instructions)
2. `people/<name>/rules.md` (that person's own rules and position guidance)
3. `people/<name>/context/career_context.md` (for full history, verified facts, goals)
4. `people/<name>/context/profiles.yaml` (for static personal data)

### Step 2: Understand the Target
Read the job description from `people/<name>/jobs/<company>_<role>/<company>_<role>.md`.
Look for:
- Required skills and experience
- Role level and scope
- Preferred background keywords
- Company stage and domain

### Step 3: Select Timeline Files
Based on relevance to the job, load the appropriate timeline YAML files.
Use the `keywords` and `emphasis` fields to match bullets to the JD.
Use `reserve` bullets when they specifically match a JD requirement.

### Step 4: Generate cv.yaml
Write a new `people/<name>/jobs/<company>_<role>/cv.yaml` in RenderCV format.
Rules:
- **You MUST only use facts from the person's `career_context.md` and `timeline/` files**
- **You MUST NOT invent experience, metrics, or achievements**
- **You MAY rephrase bullets for framing/tone**
- **You MAY select a subset of bullets** (the timeline is overfilled)
- **You MUST preserve VERIFIED FACTS** (dates, titles, institutions)
- **You SHOULD use the `positioning_focus` and `quick_reference` to guide framing**
- **You MUST follow the person's `rules.md`**

### Step 5: Render
Run `make pdf-tailored PERSON=<name> JOB=<company>_<role>` to render the tailored PDF.
(`PERSON` may be left out while `people/` holds one folder. `make pdf PERSON=<name>` renders only
the master `cv.yaml`, even if `JOB` is given.)

- The PDF goes to `people/<name>/jobs/<company>_<role>/<Name>_CV.pdf`, beside the cv.yaml;
  RenderCV names it from the name in the resume.
- Previews (Typst, Markdown, HTML, page images) go to `people/<name>/jobs/<company>_<role>/output/`, which git skips.
- **Do not commit the job folder or its PDF.** `people/` is ignored by git and never shared, so the
  folder stays on this Mac. Keep your own backup of it.
- Do not write job files anywhere outside `people/<name>/jobs/<company>_<role>/`.
- `make pdf-all PERSON=<name>` re-renders every job of that person that has a cv.yaml.

## Quick Prompt Template

```
You are a resume editor working with <name>'s career context in people/<name>/.
Use only the facts provided in the attached files.
Target job: [job description from people/<name>/jobs/<company>_<role>/<company>_<role>.md]

1. Read rules.md and career_context.md QUICK REFERENCE for positioning
2. Select relevant timeline files
3. Write cv.yaml in RenderCV format
4. Match bullets from timeline that best fit the job
5. Do NOT invent achievements
6. Render with make pdf-tailored; the job folder stays uncommitted
```

## Important Rules

1. **Facts are inviolable.** Never change dates, titles, company names, or institution names.
2. **Bullets are selection, not invention.** Choose from the timeline files. Do not write new achievements.
3. **Positioning is flexible.** The same fact framed differently for different audiences is fine.
4. **If unsure, ask.** If a JD requirement has no matching timeline bullet, flag it rather than fabricating.
5. **Do not use em dashes.** Avoid the Unicode em dash character (U+2014) in any generated resume content, source-context additions, or other agent-authored content. Use commas, colons, parentheses, or a regular hyphen where appropriate.
6. **Follow the person's own rules.** `people/<name>/rules.md` adds position guidance and corrections for that person's facts. Apply them to every resume for that person.
7. **Name the person.** Every task names the person whose folder it works in, in its first line. Claude reads and writes only that folder. If a request does not say whose it is and more than one folder exists in `people/`, ask before doing anything.
