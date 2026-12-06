# Setting up JobRadar

The [quick start](../README.md#quick-start) gets you running with one key. This page explains how
to get each key, in the order you're likely to need them. Only the first is required.

`jobradar init` asks for these and saves them in `.env` for you; you can also add them to `.env`
yourself (one `NAME=value` per line) and run `jobradar doctor` to check them.

## 1. An AI key (required)

JobRadar reads job pages and scores them against your profile with an AI model. Gemini's free
tier is enough for one person's job search.

**Gemini (recommended)**

1. Open [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and sign in with a Google account.
2. Click **Create API key**. If it asks for a project, let it create one.
3. Copy the key (it starts with `AIza`).
4. Paste it when `jobradar init` asks for `GEMINI_API_KEY`, or add `GEMINI_API_KEY=<your key>` to `.env`.

`init` tries the key once. "The key was refused" means part of it is missing: copy it again.

**Groq (instead of Gemini)**

1. Open [console.groq.com/keys](https://console.groq.com/keys) and sign in.
2. Click **Create API Key**, give it any name, and copy it (it starts with `gsk_`).
3. Answer `groq` when `jobradar init` asks for the AI provider, then paste the key.

JobRadar counts what it spends and stops for the day at `llm.daily_budget_inr` (₹15 by default),
so a mistake can't run up a bill.

## 2. A Gmail app password (for email alerts)

Without one, everything works on the dashboard and alerts are saved to `data/alerts/` instead of
emailed. To get them by email:

1. Turn on **2-Step Verification** for your Google account, if it isn't on yet:
   [myaccount.google.com/security](https://myaccount.google.com/security).
2. Open [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
3. Type a name such as `JobRadar` and click **Create**.
4. Copy the 16-letter password Google shows (it's shown once; spaces don't matter).
5. In `jobradar init`, answer yes to "Email you strong matches", give your address, and paste the
   password. `init` sends you a test email; real alerts start only if it arrives.

An app password only lets JobRadar send mail as you and read your own replies to its alerts. You
can remove it any time from the same page. Never use your normal Google password.

## 3. Telegram keys (to read job channels)

Only if you want JobRadar to read Telegram job channels. It reads as you, and never posts.

1. Open [my.telegram.org](https://my.telegram.org) and log in with your phone number (Telegram
   sends you a code in the app).
2. Click **API development tools**.
3. Fill in **App title** and **Short name** with anything (for example `JobRadar`), choose
   **Desktop** as the platform, and click **Create application**.
4. Copy **App api_id** (a number) and **App api_hash** (letters and numbers).
5. In `jobradar init`, answer yes to "Read Telegram job channels", paste both, and log in with the
   code Telegram sends you. Then pick the job channels from the list.

The login is saved in `data/tg.session`. Treat it like a password: it opens your Telegram account.

## 4. Resume PDFs (optional)

JobRadar builds a one-page resume per job with LaTeX. Install one of:

- [Tectonic](https://tectonic-typesetting.github.io): one program that downloads what it needs.
- TeX Live: `sudo apt install texlive-latex-extra` on Ubuntu or Debian.

`jobradar doctor` says whether one is found.

## 5. Pages that need JavaScript (optional)

A few career sites only show their jobs after running JavaScript. To read those too:

```bash
uv sync --extra browser && uv run playwright install chromium
```

## Check everything

```bash
uv run jobradar doctor
```

One line per part: `✓` works, `!` is an optional extra, `✗` needs fixing, with the fix under it.

For Notion, the dashboard on your phone, and every setting, see [COMMANDS.md](COMMANDS.md) and
[PHONE.md](PHONE.md).
