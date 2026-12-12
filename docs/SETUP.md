# Setting up JobRadar

The [quick start](../README.md#quick-start) gets you running with one key. This page explains how
to get each key, in the order you're likely to need them. Only the first is required.

Commands are written as `jobradar …`. With Docker, run `docker compose run --rm jobradar …`
instead; from a clone of the code, `uv run jobradar …`.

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

JobRadar builds a one-page resume per job with LaTeX. The Docker image already has it. Otherwise
install one of:

- [Tectonic](https://tectonic-typesetting.github.io/en-US/install.html): one program that downloads
  the LaTeX packages it needs the first time (that first resume takes a minute or two).
- TeX Live: `sudo apt install texlive-latex-extra` on Ubuntu or Debian.

`jobradar doctor` says whether one is found.

## 5. Pages that need JavaScript (optional)

A few career sites only show their jobs after running JavaScript. To read those too, add the
`browser` extra and download Chromium (about 400 MB). With uv:

```bash
uv tool install --force 'jobradar-agent[browser]' --with-executables-from playwright
```
```bash
playwright install chromium
```

With pip, in the same virtual environment:

```bash
~/.jobradar/bin/pip install 'jobradar-agent[browser]' && ~/.jobradar/bin/playwright install chromium
```

With Docker, set `BROWSER: "1"` under `build: args:` in `docker-compose.yml`, then build your
own image with `docker compose up -d --build` (this needs the whole repository, not just the
compose file). From a clone: `uv sync --extra browser && uv run playwright install chromium`.

## Docker

The image has JobRadar, the dashboard and LaTeX for resume PDFs. Your `config/`, `data/`,
`output/` and `.env` live in the folder with `docker-compose.yml`, the same as without Docker,
so you can switch either way.

```bash
mkdir ~/jobradar && cd ~/jobradar && curl -fsSLO https://raw.githubusercontent.com/ThePlator/JobRadar/main/docker-compose.yml
```

Copy your resume PDF into this folder, then run the guided setup and give the file's name when
it asks (the container only sees this folder):

```bash
docker compose run --rm jobradar init
```

| What | Command |
|---|---|
| Start (keeps running, restarts with the computer) | `docker compose up -d` |
| Open the dashboard | http://127.0.0.1:8080 |
| Watch the log | `docker compose logs -f` |
| Stop | `docker compose down` |
| Any other command | `docker compose run --rm jobradar doctor` (or `boards`, `stats`, …) |
| Update | `docker compose pull && docker compose up -d` |

The dashboard is published on this computer's 127.0.0.1 only. Keep the `127.0.0.1:` in `ports:`;
without it, anyone on your network could open your jobs. The container runs as user id 1000 (the
first user on most Linux machines). If `id -u` prints something else and the setup says it can't
write, give that user the folder: `sudo chown -R 1000 .`

## Windows

JobRadar also runs on Windows itself, and under WSL (Windows Subsystem for Linux) if
you use Ubuntu there.
Everything except the shell and the file paths is the same as on Linux.

### With WSL

1. Enable WSL if you haven't: `wsl --install` (Windows 11), or install WSL from the Microsoft
   Store on Windows 10.
2. Install uv inside WSL: `curl -LsSf https://astral.sh/uv/install.sh | sh`.
3. Close and reopen the terminal (or start a new one) so `~/.local/bin` is on your PATH.
4. `uv tool install jobradar-agent`.
5. Create a folder and run the setup: `mkdir ~/jobradar && cd ~/jobradar && jobradar init`.
6. `jobradar run`.

Open http://127.0.0.1:8080 in your Windows browser. WSL forwards localhost, so the dashboard
is there. (Inside the WSL terminal the same URL works too.)

A few things are different from Linux:

When `init` asks for your resume, answer with a path that WSL can read: `~/jobradar/resume.pdf`, or
`/mnt/c/Users/you/resume.pdf` for a file on the Windows drive. A Windows path such as
`C:\Users\you\resume.pdf` doesn't work in WSL.

LaTeX for resume PDFs: install Tectonic in WSL using the install command from the
[Tectonic install page](https://tectonic-typesetting.github.io/en-US/install.html), or
`sudo apt install texlive-latex-extra`. Without one, resumes can't be built; `jobradar doctor`
says so.

Keep your JobRadar folder in the WSL filesystem (for example `~/jobradar`) instead of a folder
under `/mnt/c/...`; files on the Windows drive are slow there.

The dashboard is bound to 127.0.0.1 only, so other computers can't open it. If the dashboard
doesn't open from the Windows browser, WSL may be in NAT mode without localhost forwarding.
You can enable mirrored networking (Windows 11 22H2 or later) by setting
`networkingMode=mirrored` in `.wslconfig`, then restarting WSL with `wsl --shutdown`.

### With plain Windows (PowerShell)

1. Install uv: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`.
2. Open a new terminal afterwards; uv and the `jobradar` command are installed in
   `%USERPROFILE%\.local\bin`.
3. `uv tool install jobradar-agent`.
4. Create a folder and run the setup: `mkdir jobradar; cd jobradar; jobradar init`.
5. `jobradar run`.
6. Open http://127.0.0.1:8080 in your browser.

When `init` asks for your resume, answer with a Windows path, for example
`C:\Users\you\resume.pdf`. LaTeX: install Tectonic from the
[Tectonic install page](https://tectonic-typesetting.github.io/en-US/install.html).

With pip instead, use a virtual environment; see the [quick start](../README.md#quick-start).

## Check everything

```bash
jobradar doctor
```

One line per part: `✓` works, `!` is an optional extra, `✗` needs fixing, with the fix under it.
[TROUBLESHOOTING.md](TROUBLESHOOTING.md) explains every message.

For Notion, the dashboard on your phone, and every setting, see [COMMANDS.md](COMMANDS.md) and
[PHONE.md](PHONE.md).
