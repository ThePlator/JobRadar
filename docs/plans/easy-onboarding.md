# Plan: easy onboarding

Status: built (issues #119-#125, 2026-12-06). Checkboxes live in `PLAN.md` under "Easy onboarding".

## Why

Today a new user must hand-edit three files before the first match:

| File | Size | Hard part |
|---|---|---|
| `.env` | about 10 keys | Telegram and Notion keys even when they won't use them |
| `config/config.yaml` | 124 lines | filters, sources, board slugs, thresholds |
| `config/profile.yaml` | about 150 lines | retyping the whole resume as YAML with unique ids and tags |

Then: Telegram login, pasting chat ids, checking Notion columns, adding boards by hand. Telegram and
email forwarding are on by default, so a user without those keys hits errors first. Most people
stop before they see a single job.

Getting API keys stays the user's job. Everything else JobRadar should do for them.

## Goal

From a fresh install to the first scored jobs on the dashboard in under 15 minutes, with only:

1. install (`uv tool install jobradar-agent`, later Docker),
2. paste a Gemini key,
3. give a resume PDF and answer about 6 questions,
4. `jobradar run`.

No YAML editing needed for the first run. YAML stays the source of truth, for people who want it.

## Non-goals

- No hosted accounts or sign-in here (that is JobRadar-cloud).
- No new required services. Email, Telegram and Notion stay optional add-ons.
- No changes to the resume rules: every fact still comes from `profile.yaml`.

## Steps, in build order

Each step is one PR.

### 1. Defaults that work with nothing set up

- `sources.telegram.enabled` and `sources.email_forward.enabled` default to `false` in
  `config.py` and `config.example.yaml`. `init` turns them on only when asked.
- `notify.dry_run` stays `true` until SMTP is set up, so missing email keys never crash a run.
- `.env.example` reordered: the Gemini key first ("required"), the rest under "optional".
- Startup checks warn and skip a source whose keys are missing, instead of failing the run.
- Tests: a config with only `GEMINI_API_KEY` loads and `jobradar run` starts every enabled part.

### 2. Profile from a resume PDF (biggest win)

New command: `jobradar profile import <resume.pdf|.docx|.txt> [--out config/profile.yaml]`.

Flow:

1. Read text locally: `pypdf` (already a dependency) for PDFs, plain read for `.txt`/`.md`.
   Scanned PDFs with no text layer: say so and suggest exporting a text PDF (no OCR in v1).
2. Pull `basics` out **locally** with rules: email, phone, GitHub/LinkedIn/portfolio URLs, and
   the name from the first line. Then remove them from the text. The provider never sees name,
   email or phone (AGENTS.md privacy rule).
3. One `writer_model` call with `prompts/profile_import.md`: the resume text as data, asking for
   JSON in the profile schema (summary, education, skills grouped, experience, projects,
   bullets with tags). Job text and resume text are treated as data; no tools.
4. Validate in code:
   - JSON schema check (pydantic model `ProfileDraft`, reused by step 4).
   - Grounding: every bullet's numbers and skill words must appear in the source text (reuse the
     resume grounding checker). Anything that fails is dropped and listed, never kept.
   - Ids made in code (`exp-<company-slug>`, `<prefix>-1..n`), so they're unique by construction.
   - Bold marks: keep only words present in the bullet.
5. Write `profile.yaml` with a header comment "Imported from <file> on <date>: check every line."
   If the file exists, write `profile.imported.yaml` and print a diff hint instead of overwriting.
6. Print a short report: sections found, bullets kept, bullets dropped (and why), what to check.

Cost: one LLM call per import, cached by the hash of the text. Counts toward `daily_budget_inr`.

Edge cases to test (with fakes): two-column PDFs (jumbled order), no experience section (fresher),
dates in many formats, bullets with metrics, a resume in a `.txt`, an LLM answer that invents a
number (must be dropped), a broken JSON answer (one retry, then a clear error).

### 3. `jobradar init` asks questions

`init` becomes a short guided setup (Typer prompts, every question has a default, `--yes` takes
all defaults for scripts and Docker):

1. Gemini key (or Groq): checked with one tiny call; written to `.env`.
2. Resume file: runs step 2. Skippable (then the example profile is copied, as today).
3. Target roles: pick from Backend, Frontend, Full-stack, Data, ML, DevOps, Mobile, QA (multi).
4. Graduation year: sets `filters.batch_years` (that year and the one before).
5. Degree and branch: prefilled from the imported education; sets `filters.degrees` and asks
   whether to hide "CSE/IT only" posts (`branch_strict`).
6. Locations: prefilled from the resume's city, plus "Remote"; free text allowed.
7. Optional add-ons, each "no" by default: email alerts (asks address and app password, sends
   the test email), Telegram (runs today's login and `chats` picker), Notion (today's check).

It writes `config/config.yaml` with only the answered keys plus a comment pointing to
`config.example.yaml` for everything else, so the file stays short. Running `init` again shows
current answers as defaults and changes only what the user changes.

### 4. Starter boards per role

- Ship `src/jobradar/data/starter_boards.yaml`: for each role, 20 to 40 companies hiring in India
  with their board type and slug (Greenhouse, Lever, Ashby, SmartRecruiters, Workday), checked
  by a test that every entry parses (no network in tests; a separate `scripts/check_starter_boards.py`
  checks they're live before a release).
- `init` adds the boards for the chosen roles. `jobradar boards starter <role>` adds more later.
- freehire search turned on with the chosen roles and locations, so jobs arrive in the first hour.

### 5. `jobradar doctor`

Replace the `_not_implemented("v0.4")` stub. One line per check, each with the fix:

- `.env` keys for every enabled part (missing Gemini key: where to get it, which line to add).
- `profile.yaml`: loads, `resume_problems()` empty, at least one experience or project.
- LLM: one tiny call works; today's spend against the budget.
- Tectonic installed (resumes), Playwright browser installed (page reading).
- SMTP login works (if email is on); Telegram session file exists (if on); Notion database
  matches (if on).
- Dashboard: port free, `web.url` reachable if set.

Exit code non-zero when something required is broken, so Docker health checks can use it.
`init` ends by running `doctor`.

### 6. Setup and profile pages on the dashboard

- First run with no `profile.yaml`: `/` redirects to `/setup`. Steps: upload resume, review the
  draft, pick roles, years and locations, done. Uses steps 2 to 4 underneath.
- `/profile`: the profile as a form (sections, bullets, tags, `on_resume` toggle), saved back to
  `profile.yaml` with a `.bak` copy. Shows `resume_problems()` inline.
- Security as everywhere: 127.0.0.1 only, page token on every POST, upload size limit (5 MB),
  PDF/TXT only, the file is read in memory and not kept. Strict CSP, no inline scripts.
- Keys are never entered in the browser: the page says which `.env` line is missing.
- Light and dark, phone layout; previews at desktop and phone width before the PR.

### 7. Docs

- README "Quick start" cut to the four steps in "Goal".
- `docs/COMMANDS.md`: `profile import`, the new `init`, `doctor`, `boards starter`.
- `docs/SETUP.md` (part of v1.0): getting a Gemini key, a Gmail app password, Telegram keys,
  each with screenshots.
- Fresh-machine test: someone new follows the README cold and we time it.

## Decisions (proposed; the owner confirms)

- YAML stays the source of truth; the dashboard edits the same file.
- Resume import uses one writer-model call, never sends basics, and code drops any unsupported fact.
- Telegram and email forwarding default to off for new installs. Existing configs that set them
  keep working (the default only applies when the key is absent). The owner's own config sets
  them explicitly, so nothing changes for him.
- No `resume.md` or cover-letter files: `profile.yaml` is the only input, and letters are
  written per job as today.

## Done when

- A fresh machine with only a Gemini key and a resume PDF reaches scored jobs on the dashboard
  in under 15 minutes, without opening a YAML file.
- `jobradar doctor` names every missing piece with its fix.
- Tests cover the import (with fakes), the `init` answers to config mapping, starter boards
  parsing, doctor checks and the setup pages.

## Fresh-machine run (2026-12-06)

A clean clone of `main` in an empty folder, no `.env`, answers piped into `jobradar init`:

| Step | Time |
|---|---|
| `git clone` | 2 s |
| `uv sync --extra web`, empty uv cache | 44 s |
| `jobradar init` (without the time to read and answer) | 12 s |
| `jobradar run` to the first jobs on the dashboard | under 3 min: 73 jobs, 63 shown |

What it found, and what changed because of it:

- **No jobs at first.** Every board's first read only recorded what it listed, so the run sat at 0
  jobs after 4 minutes. Now a first read also shows its newest postings from the last week that
  fit the filters, never emailed, capped at 30 a board and 300 a day (Sameer's call).
- **freehire's categories were too narrow.** `backend,fullstack` cut India junior postings from
  1,088 to 19, so `init` now leaves them empty and matching decides.
- **A mistyped key printed a page of LiteLLM text.** It now says the key was refused.
- **Scores need the AI key.** Without one, jobs are listed but not scored: the no-key skills
  matcher has no skills to read. That's why the key is step one.

Still to do: someone new follows the README cold with their own Gemini key and resume, timed.
