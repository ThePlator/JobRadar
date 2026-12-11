# Troubleshooting

Start with:

```bash
jobradar doctor
```

(With Docker: `docker compose run --rm jobradar doctor`; from a clone: `uv run jobradar doctor`.)

It prints one line per part of JobRadar: `✓` works, `!` an optional extra is missing, `✗` needs
fixing, `·` switched off. The fix is printed under each problem. This page explains each message
in more detail. `doctor --quick` skips the checks that go over the internet (the AI key, the
email login, Notion and the phone address).

Run every command from the folder where you ran `jobradar init`: that's where JobRadar looks for
`config/`, `.env` and `data/`.

## Config

**✗ Config: config/config.yaml not found** (or any other message on this line)
JobRadar couldn't read its settings. If the folder is new, run `jobradar init`. Otherwise the
message names the setting that's wrong. YAML is picky about spaces: each level is indented by
exactly 2 spaces, and lists start with `- `. To answer the questions again, run `jobradar init`; it keeps
what you already have unless you give a new answer.

## AI

**✗ AI key: GEMINI_API_KEY isn't set** (or `GROQ_API_KEY`)
There's no key in `.env`. Get one ([SETUP.md](SETUP.md#1-an-ai-key-required)) and add a line
`GEMINI_API_KEY=<your key>` to `.env`, or run `jobradar init`, which asks for it and tries it.

**✗ AI model gemini/…: the key was refused: check that you copied all of it**
The provider doesn't accept the key. Copy it again from
[aistudio.google.com/apikey](https://aistudio.google.com/apikey) (no spaces or quotes around it),
or create a new one there.

**✗ AI model gemini/…: RateLimitError, quota, 429 …**
The free tier's limit for today or this minute is used up. JobRadar waits and tries again by
itself; nothing is lost. If it happens every day, lower the number of boards you watch, or add a
Groq key as well.

**✗ AI model gemini/…: other errors** (connection, timeout, "model not found")
Check your internet connection. "Model not found" means `llm.extract_model` or `llm.writer_model`
in `config/config.yaml` names a model your key can't use: put back the defaults from
[config.example.yaml](../config.example.yaml).

**! AI spend today: ₹14.20 of ₹15**
JobRadar is close to its daily limit (`llm.daily_budget_inr`). At the limit, AI work pauses until
midnight and continues then; jobs keep arriving. Raise the limit only if you're on a paid plan.

## Profile

**✗ Profile: config/profile.yaml not found**
Make it from your resume: `jobradar profile import ~/resume.pdf` (or run `jobradar init`).

**✗ Profile: config/profile.yaml is not valid YAML**
The message gives the line. Usually it's indentation, or a `:` inside a sentence: put that text
in quotes.

**✗ Profile: basics.name is missing / … needs an id / id '…' is used twice**
Fix the named entry in `config/profile.yaml`. Every experience, project and bullet needs a short
unique `id:`, which resumes use to quote it.

**✗ Profile: no experience or projects**
Add at least one experience or project: matching and every resume are built from them.

**! Profile: still the example profile**
You're running on the made-up example. Run `jobradar profile import <your resume>`, then read the
result on the dashboard's **Profile** page.

## Optional tools

**! Resume PDFs: no LaTeX engine, so resumes can't be built**
Everything else works. To get resume PDFs, install Tectonic or TeX Live
([SETUP.md](SETUP.md#4-resume-pdfs-optional)). The Docker image already has one.

**! JavaScript pages: Playwright isn't installed** (or **Chromium isn't downloaded**, or
**Playwright didn't start**)
A few career sites only show jobs after running JavaScript; without a browser, JobRadar reads
those from the post text only. To add it, follow
[SETUP.md](SETUP.md#5-pages-that-need-javascript-optional) for your install. "Didn't start" on
Linux usually means missing system libraries: `playwright install --with-deps chromium`.

## Email

**· Email: dry run: alerts are saved to data/alerts/**
Not a problem: email is off. Alerts are written to `data/alerts/` and shown on the dashboard. To
get them by email, run `jobradar init` and say yes to email alerts.

**✗ Email: EMAIL_ADDRESS, EMAIL_APP_PASSWORD aren't set**
Email is switched on (`notify.dry_run: false`, or email forwarding) but `.env` has no login. Get
a Gmail app password ([SETUP.md](SETUP.md#2-a-gmail-app-password-for-email-alerts)) and run
`jobradar init`, or add both lines to `.env`.

**✗ Email: login rejected: check EMAIL_APP_PASSWORD**
Gmail refused the password. It must be a 16-letter app password, not your normal Google password,
and it stops working if you remove it or change your Google password. Create a new one, put it in
`.env`, then run `jobradar alerts --test`. JobRadar doesn't keep retrying, so your account can't
get locked.

**✗ Email: couldn't reach smtp.gmail.com**
No connection to the mail server: check your internet connection, or a firewall or VPN that
blocks port 587. If you changed `email.smtp_host` or `email.smtp_port`, check them.

## Telegram

**· Telegram: sources.telegram.enabled: false**
Not a problem: Telegram is off. To read job channels, run `jobradar init` and say yes to Telegram.

**✗ Telegram: TG_API_ID, TG_API_HASH aren't set**
Get them at [my.telegram.org](https://my.telegram.org) ([SETUP.md](SETUP.md#3-telegram-keys-to-read-job-channels)),
then run `jobradar init`.

**✗ Telegram: not logged in**
There's no saved login (`data/tg.session`). Run `jobradar init`, answer yes to Telegram, and enter
the code Telegram sends you. With Docker, use `docker compose run --rm jobradar init` so it can
ask for the code.

## Notion

**· Notion: the dashboard is your tracker**
Not a problem: Notion is off by default, and the dashboard shows everything.

**✗ Notion: NOTION_TOKEN, NOTION_DATABASE_ID aren't set** (or any other Notion message)
Notion is switched on but can't be used. Add the token and database id to `.env`, check the
database is shared with your integration, or set `notion.enabled: false` in
`config/config.yaml`.

## Dashboard

**✓ Dashboard: http://127.0.0.1:8080 is in use (JobRadar running?)**
Usually JobRadar itself is already running. If not, another program has that port and the
dashboard takes the next free one (8081, 8082 …); the log says which. To pick one yourself, set
`web.port` in `config/config.yaml`. With Docker, change the first number in `ports:` instead
(`"127.0.0.1:8090:8080"`).

**! Phone address: https://…ts.net: …**
The address in `web.url` didn't answer. Check that Tailscale is on, on both this computer and
your phone, and that `tailscale serve` is still running ([PHONE.md](PHONE.md)).

## Still stuck?

[COMMANDS.md](COMMANDS.md#fixing-common-problems) covers problems `doctor` can't see (no alert
emails, a good job hidden, an ad shown as a job). Otherwise open an
[issue](https://github.com/ThePlator/JobRadar/issues) with what `jobradar doctor` prints; it
never shows your keys.
