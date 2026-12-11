# JobRadar commands

Every command you need to set up, run, watch, tune and develop JobRadar, with what it does. Run them from the project folder (`cd JobRadar`).

- [First-time setup](#first-time-setup)
- [Start, stop, restart](#start-stop-restart)
- [JobRadar commands](#jobradar-commands)
- [Watching what happens](#watching-what-happens)
- [Changing settings](#changing-settings)
- [Updating to a new version](#updating-to-a-new-version)
- [Files and folders](#files-and-folders)
- [Fixing common problems](#fixing-common-problems)
- [Development](#development)

## First-time setup

```bash
uv sync
```
Installs JobRadar, its dependencies and the dashboard into `.venv/` (or `pip install jobradar-agent` without a clone). [SETUP.md](SETUP.md) shows how to get each key before you start.

```bash
uv run jobradar init
```
A short guided setup; press Enter to keep the value in [brackets]. It asks for:

1. Your AI provider and key (Gemini's free tier, or Groq). The key is tried once and saved in `.env`.
2. Your resume, to make `config/profile.yaml` from it (the same as `profile import` below). Leave it blank to start from the example profile.
3. The roles you want (pick numbers or type your own), your graduation year, your degree, whether to hide "CSE/IT only" jobs, and the cities you'd work in. If you watch no company boards yet, it offers the starter boards for your roles (see `boards starter` below) and freehire.me's search. A board's first read shows its newest postings from the last week that fit you (not emailed), so jobs appear within minutes of `jobradar run`.
4. Optional extras, each "no" unless you already use it: email alerts (sends a test email, then turns off dry run), Telegram (logs in, then you pick the job channels from a list) and Notion (checks your database).

It writes a short `config/config.yaml` with only your answers; every other setting keeps its default (see `config.example.yaml`). Run it again any time: it shows your current answers and changes only what you change. Before it rewrites an existing `config.yaml` it asks, and keeps the old file as `config.yaml.bak-<date>` (comments in that file aren't carried over). `--yes` takes every default without asking. At the end it runs `jobradar doctor --quick` and shows anything left to fix.

```bash
uv run jobradar profile import path/to/resume.pdf
```
`init` does this for you; use it on its own to import again later. Makes `config/profile.yaml` from your resume (a PDF, `.txt` or `.md`), so you don't type it in by hand. Your name, email, phone and links are read on your computer and never sent to the AI; the rest goes to Gemini in one call. Anything the AI returns that your resume doesn't say (a number, a skill, a company) is left out and listed. If you already have a profile it isn't touched: the import goes to `config/profile.imported.yaml` (or use `--force`). Check every line afterwards; `jobradar resume` shows it as a PDF. A scanned resume (an image) can't be read: export a text PDF from Word or Google Docs.

```bash
uv run jobradar chats
```
Lists every Telegram chat your account can read, with the ids to paste into `sources.telegram.chats` in `config/config.yaml`.

```bash
uv run jobradar alerts --test
```
Sends you one example alert email, so you know Gmail sending works.

## Start, stop, restart

JobRadar runs inside a `tmux` session called `jobradar`, so it keeps running after you close the terminal.

| What | Command |
|---|---|
| Start | `tmux new -d -s jobradar "uv run jobradar run 2>&1 \| tee -a data/run.log"` |
| Stop | `tmux kill-session -t jobradar` |
| Restart (after a config change or update) | stop, then start |
| Is it running? | `tmux ls` (shows `jobradar: 1 windows …` when it is) |
| Look at it live | `tmux attach -t jobradar`, then leave with `Ctrl+b` then `d` |

Don't press `Ctrl+c` inside the attached session: that stops JobRadar.

To run it in the foreground instead (stops when you close the terminal):

```bash
uv run jobradar run
```

### With Docker

The image has everything: the dashboard, Tectonic for resume PDFs (with its LaTeX packages already downloaded) and, if you ask for it, Chromium for JavaScript pages. Your `config/`, `data/`, `output/` and `.env` stay in the folder with `docker-compose.yml`, the same as without Docker.

| What | Command |
|---|---|
| Set up (once) | `docker compose run --rm jobradar init` |
| Start | `docker compose up -d`, then open http://127.0.0.1:8080 |
| Stop | `docker compose down` |
| Watch it | `docker compose logs -f` |
| Any command | `docker compose run --rm jobradar <command>`, for example `doctor` |
| Update | `git pull`, then `docker compose up -d --build` |

The dashboard is published on this computer's 127.0.0.1 only. Keep the `127.0.0.1:` in `ports:`; without it, anyone on your network could open your jobs. For JavaScript-only job pages, set `BROWSER: "1"` under `build: args:` in `docker-compose.yml` (adds about 400 MB). The container runs as user id 1000; if your own id is different (`id -u`), it can't write to the folder.

On every start, JobRadar catches up on Telegram posts it missed, re-scores open jobs if you changed weights or thresholds, re-matches them if you edited your profile, and schedules the next digest.

## JobRadar commands

| Command | What it does |
|---|---|
| `jobradar run` | Start everything: Telegram reader, page reading, matching, Notion sync, alerts, digests, and the dashboard at http://127.0.0.1:8080 (`web.enabled: false` leaves it out) |
| `jobradar web` | The dashboard at http://127.0.0.1:8080: today's good matches, your applications board, every job, the digest, and buttons to change a status (Notion follows when it's on) |
| `jobradar init` | First-time setup (see above) |
| `jobradar chats` | List Telegram chats with their ids |
| `jobradar add <url>` | Process one job link by hand and add it to Notion |
| `jobradar extract --missing` | Read jobs that were only listed (from before page reading existed) |
| `jobradar extract --compare` | Check how well free reading (page data, post labels) agrees with earlier Gemini answers |
| `jobradar stats --days 7` | Posts received, jobs created, reposts merged, ads hidden, likely duplicates, failed tasks |
| `jobradar retry --failed` | Put failed tasks back in the queue; they run on the next `jobradar run` |
| `jobradar boards` | Company job boards you watch: postings, how many were passed on, last read, problems, and each board's newest posting with why it passed or was skipped |
| `jobradar boards --check` | Read every board now. A board's first read records what it lists and shows you its newest postings from the last week that fit your filters (at most 30 a board, 300 a day across all boards), without emailing you about them |
| `jobradar boards add <link>` | Add a board to config.yaml after checking it exists, e.g. `jobradar boards add https://jobs.lever.co/meesho --name Meesho`, `jobradar boards add greenhouse stripe --name Stripe`, a Workday careers link (`jobradar boards add https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite --name NVIDIA`; it must have an India location filter), or an Oracle careers link (`jobradar boards add https://fa-etvl-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/jobs --name Zensar`; sites with more India postings than one read takes still pass on new ones, which Oracle lists first). Shows how many postings pass your filters now. Restart to start watching it |
| `jobradar boards starter [role ...]` | Add ready-made company boards that hire for your roles (53 boards, each read fine before release): `jobradar boards starter backend data`, or with no roles, your profile's `target_roles`. Roles: software, backend, frontend, fullstack, data, ml, devops, mobile, qa (or names like "Backend Engineer"). Boards you already watch are skipped; comments in config.yaml stay. `--list` only lists them. Restart to start reading them |
| `jobradar boards remove <name>` | Remove a board from config.yaml by its name, board name or link (`--ats lever` if the name is in several sections). Restart to stop reading it |
| `jobradar freehire` | freehire.me's job search (`sources.freehire`): on or off, last read, postings in the search, how many were passed on, the newest one and why it passed or was skipped |
| `jobradar freehire --check` | Read the search now (the first read shows its postings that fit you, at most 30, without emailing you about them) |
| `jobradar pages` | Pages you watch for announcements (hiring-drive pages): posts made, last read, last change, state (watching, backing off, paused, blocked) and the last problem |
| `jobradar pages --check` | Read every page now (the first read only records a baseline) |
| `jobradar pages add <name> <url>` | Watch a page, e.g. a company's hiring-drive page: reads it once (robots.txt obeyed) and adds it to `sources.pages.watch` in config.yaml. Pick the page that lists the drives, not the careers home page. Restart to start watching it |
| `jobradar pages remove <name>` | Stop watching a page (by its name or address). Restart to stop reading it |
| `jobradar pages resume <name>` | Read a paused page (refused 3 times, or needs a login) or a robots.txt-blocked page again from its next turn |
| `jobradar alerts --test` | Send yourself a test alert email (works even in dry run) |
| `jobradar digest --now` | Send the morning/evening digest for the current window right away |
| `jobradar skills` | Skills your good matches named in the last 7 days that your profile doesn't list (`--days 30` for longer) |
| `jobradar sources` | Each chat, board or page you applied from, and how many of those applications reached the next round |
| `jobradar replies --check` | Read the inbox now for "I applied" / "Not interested" / "I followed up" button emails and update the jobs |
| `jobradar followups` | Jobs you set to Applied: days without a reply and when a follow-up draft is due (`--now` emails the due ones) |
| `jobradar profile import <file>` | Make `config/profile.yaml` from your resume (see [First-time setup](#first-time-setup)) |
| `jobradar resume <job_id>` | Build a tailored resume for that job (a new version) |
| `jobradar resume review <job ID or company>` | Have a panel of five AI reviewers read that job's latest resume and say what to fix (see below) |
| `jobradar doctor` | Checks the setup, one line each with the fix for anything wrong: config, AI key (one tiny call per model), today's AI spend, profile, LaTeX for resume PDFs, the browser for JavaScript pages, and email, Telegram and Notion when they're on, and the dashboard port and phone address. `✗` must be fixed (it exits 1, so it works as a Docker health check); `!` is optional. `--quick` skips the checks that go over the network |

Prefix each with `uv run`, e.g. `uv run jobradar stats --days 3`.

### `jobradar add <url>`

```bash
uv run jobradar add "https://careers.example.com/jobs/123"
```
Treats the link as if it was posted in a channel: cleans it, reads the page, matches it against your profile and creates or updates its Notion row. A link JobRadar already knows only gets a new sighting.

### `jobradar extract`

```bash
uv run jobradar extract --missing
```
Queues every job that has no details yet. `jobradar run` then reads them from page data and post labels, asking Gemini only when those miss role or company.

```bash
uv run jobradar extract --compare --examples 5
```
Re-reads jobs Gemini read earlier with the free layers and prints, per field, how many were found and how often they agree. `--examples 5` shows up to 5 disagreements per field. Add `--refetch` to download the pages again first (slow: one request per second per site, with no progress output).

### `jobradar resume`

```bash
uv run jobradar resume
```
Builds your profile as written into `output/profile_preview.pdf` (and `.tex`), to check the layout, and reads its text the way hiring software does: "✓ reads cleanly as text", or what's wrong (email or phone missing as text, dates with a long dash, words run together). Needs a LaTeX engine: Tectonic, or `sudo apt install texlive-latex-extra`.

```bash
uv run jobradar resume a7321a04
```
Builds a tailored resume for that job (the first 8 characters of its Job ID in Notion) as a new version, e.g. `output/Salesforce_SoftwareEngineeringMTS_20261014_v1.pdf` with its `.tex`. Prints anything the checker undid ("kept your wording: …"), the same text check, and how many of the job's skills that you have are on the page. `--plain` skips tailoring; `--template path/to/your.tex.j2` uses another layout. JobRadar also builds one by itself when a job first scores 85+ (`scoring.auto_resume_above`, at most `resume.max_per_day`) and when you set a job to Shortlisted.

```bash
uv run jobradar resume review a7321a04
uv run jobradar resume review stripe
```
A review of that job's latest resume, only when you ask (it never runs by itself). Give the job's ID (the first characters do) or a company: with several jobs there, it lists them, the ones with a resume first, and asks which. A job with no resume gets one built first.

- **Code checks first, free:** still one page, what hiring software reads from the PDF, the job's skills you have that the resume doesn't show, and the ones it asks for that your profile doesn't list.
- **Then five reviewers**, one AI call each, at the same time (about half a minute): a recruiter, a tech lead, an ATS and keyword check, a devil's advocate and an impact editor. Their scores are weighted into one score out of 10 (the tech lead counts most).
- **Every finding quotes your resume exactly**, with the problem and the fix; a comment that doesn't quote the resume is left out. Blockers come first.
- Your name, email, phone and links are cut from the text before any reviewer sees it. Asking again about the same resume costs no AI calls (the answers are kept). The 5 calls count toward `llm.daily_budget_inr`; when it's used up, it says so. With no AI key, only the code checks run.

```bash
uv run jobradar resume review a7321a04 --apply
```
Reviews it, then fixes what the review found and reviews again, at most 2 rounds (about 6 AI calls each); it stops as soon as nothing is blocking. Each round is a new resume version, and the old ones stay. The fixes go through the same checks as every resume: only facts from `profile.yaml`, numbers as written, one page. A number or skill the rewrite adds anyway is put back to your own words and listed ("kept your wording"). A fix your profile can't support, such as a skill you don't have, is never made up: it stays in the list for you to add to `profile.yaml` if it's true. Each round prints the score before and after, the blockers left, and the lines that changed.

### `jobradar stats`

```bash
uv run jobradar stats --days 3
```
A report for the last N days: posts received, posts without a job link, jobs created, reposts merged, ads hidden, likely duplicates (same job under different links), per-chat counts and recent failures.

### `jobradar retry --failed`

```bash
uv run jobradar retry --failed
```
A task fails after 5 attempts (e.g. a site down for hours). This puts them back; they run the next time JobRadar is running.

### `jobradar skills`

```bash
uv run jobradar skills
```
Counts, across your good matches (score at or above `scoring.alert_above`) from the last 7 days, the technologies they name that your profile doesn't list: "AWS 7, Google Cloud 6, Kubernetes 5…", each counted once per job and shown when two or more jobs name it. A job's skills are its stated skill list plus known technology names in its page and post; words that are also plain English (Go, Spring, Express) count only from stated lists. The first digest of each week shows the same list (`notify.skill_gaps: false` turns that off). If you already know one, add it to `skills:` in profile.yaml so matching counts it. It also warns if a skill in profile.yaml was cut in two at a comma inside brackets.

### `jobradar sources`

```bash
uv run jobradar sources
```
One line per Telegram chat, company board or page you applied from: a mark per application (● reached Interview or Offer, ○ no reply yet, x rejected) and "1 of 4". Only sources with at least one application are listed. A job carried by two sources counts once in each and once in the total, and a repost doesn't count twice. A status you changed again within 10 minutes is taken as a misclick and ignored. The Applications page shows the same list above the board.

### `jobradar web`

The dashboard comes with every install; nothing extra to add.

```bash
uv run jobradar web
```
`jobradar run` starts the dashboard too and prints its address (normally http://127.0.0.1:8080); `jobradar web` opens it on its own, when the agent is off. It reads JobRadar's own database either way; changes you make wait in the queue until `jobradar run` is running. Pages:

- **Today**: good matches (score at or above `scoring.alert_above`) from the last 3 days that you haven't acted on, best first.
- **Applications**: a board of every job you moved past New: Shortlisted (and Resume ready), Applied, Interview, Offer or rejected.
- **All jobs**: search everything about a job (its page, the posts about it, skills, places: "kafka" finds every job that mentions Kafka, with the words highlighted), filter by status, score, how recently it was first seen, place, remote or hybrid, and where it came from, and sort by newest, oldest, score or relevance.
- **Skills**: the skills your good matches ask for that your profile doesn't list, and the ones it does, over 7, 30 or 90 days, each with the jobs that asked; **What exactly do they want?** opens a skill's own page (which jobs must have it, which take it as one of a few like "AWS, Azure or GCP", which call it a plus, which take a skill you already have instead, and the services or topics they name with it). **I know …** adds a skill to `profile.yaml` (to the one-line `additional: [...]` list under `skills:`, with a backup next to it) so matching counts it after the next restart.
- **A job's page**: **Resume for this job** (every version: open the PDF, the cover letter written next to it, and the resume check: contact details, dates, headings, and which of the job's skills are on it), **Build resume** / **Build a new version** (the page updates when it's ready), the **follow-up email** for an Applied job (the same draft the reminder sends, with Copy and Open in mail), why it scored what it did, the job's details, where it was posted, your status history, the resumes and letters built for it, and the page text JobRadar read.
- **Resume review** (on a job's page, under its resumes): **Review this resume** runs the same panel as `jobradar resume review` in the background (5 AI calls, about a minute, while `jobradar run` is running), and the page shows the score, what to fix before you apply, and each finding with the line it quotes, who said it and the fix. **Apply fixes** rebuilds and reviews again, as `--apply` does. Nothing runs until you click. A review of an older version says so. Without an AI key the page says which `.env` line to add.
- **Profile**: your `profile.yaml` as a form: about you, summary, skills (one `group: a, b` per line), education, and each experience and project with its bullets and tags. Edit a bullet, add one in an empty box, empty one to remove it, untick **On resumes** to keep an item off every resume, or add a whole new item. Ids stay as they were and new ones are made for you; anything the form doesn't show (such as `answers`) is kept. Saving keeps the old file as `profile.yaml.bak-<date>`, and nothing is saved while a problem (such as a missing name) is listed.
- **Setup**: shown instead of Today when there's no profile yet. Give it your resume (PDF, `.txt` or `.md`, up to 5 MB; read in memory, never saved; your name, email and phone stay on this computer) and it makes your profile, the same as `jobradar profile import`. Then pick roles, graduation year, degree, cities and the starter boards, the same answers as `jobradar init`. Keys are never typed into the page: it says which `.env` line to add.

Change a status right on the page: **I applied**, **Shortlist** and **Not interested** on new jobs; **Interview**, **I followed up**, **Rejected** and **Offer** on applications (each button only moves a job forward, like the email buttons); and **Change status** on a job's page for any status, to fix a mistake. A toast offers **Undo**. Notion follows within a minute while `jobradar run` is running (the change waits in the queue until then), unless `notion.enabled: false`. Shortlisting a job with no resume queues one, as in Notion. Only this computer can open it (`web.host: 127.0.0.1`); to open it on your phone, share it over Tailscale and set `web.url` ([PHONE.md](PHONE.md)). If port 8080 is taken, it uses the next free one up to 8089 and says which; `web.port` sets another.

### `jobradar replies --check`

```bash
uv run jobradar replies --check
```
Every job card in alerts, digests and reminders has **I applied** and **Not interested** buttons; follow-up emails have **Send to recruiter** and **I followed up**. A button opens a ready email to yourself: press Send and, while `jobradar run` is running, JobRadar reads it from your inbox within 2 minutes (IMAP, with the same `EMAIL_ADDRESS` and app password that send alerts), sets the job to Applied or Skipped (or its Followed Up date) in Notion, and archives that email. Only emails from a button JobRadar sent you count: each carries a signature only your JobRadar can make. The same check reads new mail from companies you set to Applied or Interview (and only theirs): an interview invite, online test or rejection gets you an email like "Rubrik replied: interview invite?" with a **Yes, set Interview** button; nothing changes until you tap it (`notify.company_replies: false` turns this off). `--check` reads the inbox once now. Gmail needs IMAP on (Settings, Forwarding and POP/IMAP); it usually is. Turn the buttons off with `notify.email_actions: false`.

### `jobradar followups`

```bash
uv run jobradar followups
```
Lists each job whose Status you set to Applied in Notion, the day you applied and when its follow-up draft is due ("next draft 29 Oct", "due now", "done: 2 follow-ups sent"). While `jobradar run` is running, JobRadar emails you a short follow-up draft 10 days after Applied with no reply (`notify.followup_after_days`), at most twice per job, between 08:00 and 22:00. The draft uses only your role, company, applied date and skills already on your resume. JobRadar never sends it: you send it to the recruiter, then set the **Followed Up** date in Notion, which restarts the 10 days. Setting Interview, Rejected or any other Status stops the reminders. `--now` emails the ones that are due right away.

### `jobradar alerts --test` and `jobradar digest --now`

```bash
uv run jobradar alerts --test
```
Sends "[JobRadar] Test email: alerts reach you" with an example job card to `NOTIFY_TO` (or `EMAIL_ADDRESS`).

```bash
uv run jobradar digest --now
```
Builds the digest for the time since the last slot (09:00 or 19:00) and sends it, or saves a preview in dry run. Prints "nothing new… not sent" when there is nothing to report.

## Watching what happens

Everything JobRadar does is written to `data/run.log`.

| What | Command |
|---|---|
| Follow the log live (`Ctrl+c` stops watching only) | `tail -f data/run.log` |
| Follow only the important lines | `tail -f data/run.log \| grep --line-buffered -E "new job\|job extracted\|job matched\|job hidden\|alert email\|would have emailed\|digest\|budget\|ERROR\|Traceback"` |
| What the company boards found, and why each posting was skipped | `grep -E "board posting (passed\|skipped)" data/run.log \| tail -20 \| cut -c1-200` |
| What freehire found, and why each posting was skipped | `grep -E "freehire posting (passed\|skipped)" data/run.log \| tail -20 \| cut -c1-200` |
| What the watched pages did | `grep -E "page (baseline\|changed\|refused\|redesigned\|unavailable\|not usable)" data/run.log \| tail -20 \| cut -c1-200` |
| Watch for alerts | `tail -f data/run.log \| grep --line-buffered -E "new job\|decision=alert\|alert skipped\|alert email sent\|could not send"` |
| Jobs hidden because their posting had already closed | `grep "posting closed on the hiring site" data/run.log \| tail -20 \| cut -c1-160` |
| Closing-soon reminders for jobs you shortlisted | `grep -E "closing reminder\|already closed; no reminder" data/run.log \| tail` |
| Resumes built, and anything the checker undid | `grep -E "resume built|resume check|resume skipped" data/run.log \| tail -20 \| cut -c1-200` |
| What was hidden today, and why | `grep "job hidden" data/run.log \| grep "$(date +%F)" \| cut -c1-160` |
| Emails sent | `grep -E "alert email sent\|digest sent" data/run.log \| tail` |
| Problems only | `grep -E "WARNING\|ERROR\|Traceback" data/run.log \| tail -20` |
| Jobs read without Gemini | `grep 'job extracted' data/run.log \| grep -c 'llm=False'` |
| Dry-run previews | `ls data/alerts/` (open any `.html` file in a browser) |

What the main log lines mean:

| Line | Meaning |
|---|---|
| `telegram listening chats=7` | Connected and waiting for posts |
| `new job` | A new job link arrived |
| `duplicate job, added sighting` | A repost of a job JobRadar already has |
| `link hidden … reason=promo` | A channel ad or promo link, hidden |
| `job extracted … llm=False` | Details read from page data or post labels, no Gemini call |
| `job matched score=86 … decision=inbox` | Scored and kept in your Notion Inbox |
| `job matched … decision=alert` | A strong match: an alert email is on its way |
| `alert skipped why=…` | Strong, but too old or its deadline passed |
| `job hidden why=not eligible: …` / `weak match (32)` | Hidden in Notion, with the reason |
| `alert email sent` / `digest sent` | An email went out |
| `dry run: would have emailed` | Dry run is on: a preview was saved instead |
| `kept your Notion status` | JobRadar wanted to hide a job you had already moved, and left it alone |
| `daily LLM budget reached` | Gemini work paused until midnight |
| `task error, will retry` | A temporary failure (site or Gemini busy); retried automatically |

## Changing settings

Settings live in `config/config.yaml`; secrets in `.env`; your profile in `config/profile.yaml`. **Restart JobRadar after any change.**

Check the config is valid before restarting:

```bash
uv run python -c "from jobradar.config import load_settings; s = load_settings(); print('config OK')"
```

Common changes (`config/config.yaml`):

| To… | Set |
|---|---|
| Get more or fewer alerts | `scoring.alert_above` (75 = more, 85 = only very strong) |
| Hide fewer or more weak jobs | `scoring.hide_below` (default 40) |
| Send real emails instead of previews | `notify.dry_run: false` |
| One email per job instead of grouping follow-ups | `notify.alert_batch_minutes: 0` |
| Limit emails per day | `notify.max_alerts_per_day` |
| Change digest times | `notify.digest_times: ["09:00", "19:00"]` |
| Turn the digest off | `notify.digest: false` |
| Let Gemini do more per day | `llm.daily_budget_inr` (an estimate at list price; ₹0 on the free tier) |
| Ask Gemini for every job (adds summaries and skills) | `llm.extract_mode: always` |
| Hide or keep "CSE/IT only" jobs | `matching.branch_strict: true` / `false` |
| Graduation years you accept | `filters.batch_years: [2025, 2026]` |
| Cities (empty = anywhere) | `filters.locations: []` |
| Never show a company | `filters.exclude_companies: ["Acme"]` |
| Re-weight the Match Score (free, no new Gemini calls) | `matching.weights` |
| Add or remove a channel | `sources.telegram.chats` (ids from `jobradar chats`) |
| Ignore a site or ad link | `links.deny: ["example.com/courses"]` |
| Stop using Notion (the dashboard keeps everything) | `notion.enabled: false` |
| Read Telegram job channels (off by default; needs `TG_API_ID` and `TG_API_HASH`, then `jobradar init`) | `sources.telegram.enabled: true` |
| Read jobs you forward by email (off by default; needs `EMAIL_ADDRESS` and `EMAIL_APP_PASSWORD`) | `sources.email_forward.enabled: true` |
| Open the dashboard on your phone | `web.url: https://laptop.tail1234.ts.net` ([PHONE.md](PHONE.md)) |

Editing `config/profile.yaml`, `filters` or `matching.branch_strict` re-matches all open jobs at the next start: about one Gemini call per job.

## Updating to a new version

```bash
git pull
```

```bash
uv sync
```

Then restart (stop, then start). New database columns and tables are added automatically on start.

## Files and folders

| Path | What it is | Safe to delete? |
|---|---|---|
| `config/config.yaml` | Your settings | No |
| `config/profile.yaml` | Your education, skills, experience, projects | No |
| `.env` | Keys and passwords | No, and never share or commit it |
| `data/jobradar.db` | Every job, match, alert and task | No: this is JobRadar's memory |
| `data/tg.session` | Your Telegram login | Only to log out (then run `jobradar init` again); never share it |
| `data/run.log` | The log | Yes (JobRadar starts a new one) |
| `data/alerts/` | Dry-run previews of alerts and digests | Yes |
| `output/` | Generated resumes (v0.3) | Yes |

Back up before risky changes:

```bash
cp -r data data-backup
```

## Fixing common problems

| Problem | What to do |
|---|---|
| `tmux kill-session` says "no server running" | JobRadar wasn't running. Just start it |
| No alert emails | Check `notify.dry_run` is `false`, run `jobradar alerts --test`, and check the log for `decision=alert`. Each job alerts once, only if first seen in the last 2 days with its deadline not passed |
| `email login rejected` | The Gmail app password in `.env` is wrong or revoked: create a new one. JobRadar doesn't retry, so your account can't get locked |
| `daily LLM budget reached` | Wait until midnight, or raise `llm.daily_budget_inr` and restart |
| A good job was hidden | Look at its reason in the log or Notion; adjust `scoring.hide_below`, `matching.branch_strict` or `filters`, or tell us in an issue |
| An ad shows up as a job | Add its link to `links.deny`, or report it with the "Ad or link" issue template |
| Tasks failed | `jobradar retry --failed`, then make sure JobRadar is running |
| Config error on start | The message names the setting; YAML needs exactly 2 spaces per level |

## Development

```bash
uv run pytest -q
```
Runs the tests (no network, no real keys needed).

```bash
uv run ruff check .
```
```bash
uv run ruff format .
```
```bash
uv run mypy
```
Lint, format and type-check: CI runs the same.

```bash
uv run pre-commit install
```
Runs the checks (and secret scanning) on every commit.

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the full workflow, and [RELEASING.md](RELEASING.md) for making a release.
