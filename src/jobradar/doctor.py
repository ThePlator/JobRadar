"""`jobradar doctor`: one line per check, each problem with the fix.

Exit code 1 when something switched on is broken (Docker health checks can use it).
Missing optional tools (a LaTeX engine for resumes, a browser for JavaScript pages) are
warnings: JobRadar runs without them. `--quick` skips the checks that go over the network
(the AI key, email login, Notion, the phone address).
"""

from __future__ import annotations

import importlib.util
import smtplib
import ssl
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from jobradar.clock import to_iso
from jobradar.config import ConfigError, Settings
from jobradar.profile import load_profile, resume_problems

Status = Literal["ok", "warn", "fail", "off"]
KEY_URLS = {"gemini": "https://aistudio.google.com/apikey", "groq": "https://console.groq.com/keys"}
SESSION_FILE = Path("data/tg.session")


@dataclass
class Check:
    name: str
    status: Status
    detail: str
    fix: str = ""


async def check_key(model: str, key: str) -> str | None:
    """One tiny completion with this key: None when it works, else what went wrong, short."""
    import litellm
    from litellm import exceptions as llm_errors

    litellm.suppress_debug_info = True  # no "Give Feedback / Get Help" banner on errors
    try:
        await litellm.acompletion(
            model=model,
            api_key=key,
            max_tokens=5,
            timeout=30,
            messages=[{"role": "user", "content": "Reply with OK."}],
        )
    except llm_errors.AuthenticationError:
        return "the key was refused: check that you copied all of it"
    except Exception as e:  # any other failure means the key can't be used right now
        return " ".join(str(e).split())[:200]
    return None


def smtp_login(settings: Settings) -> str | None:
    """Log in to the SMTP server (nothing is sent): None when it works."""
    secrets, email = settings.secrets, settings.config.email
    if not secrets.email_address or secrets.email_app_password is None:
        return "EMAIL_ADDRESS / EMAIL_APP_PASSWORD missing"
    try:
        with smtplib.SMTP(email.smtp_host, email.smtp_port, timeout=20) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(secrets.email_address, secrets.email_app_password.get_secret_value())
    except smtplib.SMTPAuthenticationError:
        return "login rejected: check EMAIL_APP_PASSWORD (an app password, not your password)"
    except (smtplib.SMTPException, OSError) as e:
        return f"couldn't reach {email.smtp_host}: {e}"
    return None


async def notion_check(settings: Settings) -> str | None:
    from jobradar.queue.tasks import PermanentError, RetryableError
    from jobradar.sinks import notion

    try:
        sink = await notion.connect(settings)
    except (ConfigError, PermanentError, RetryableError) as e:
        return str(e)
    await sink.aclose()
    return None


async def url_check(url: str) -> str | None:
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            resp = await client.get(url)
    except httpx.HTTPError as e:
        return str(e) or type(e).__name__
    return None if resp.status_code < 500 else f"answered {resp.status_code}"


async def browser_check() -> str | None:
    """None when Playwright and its Chromium are installed; else what's missing."""
    if importlib.util.find_spec("playwright") is None:
        return "Playwright isn't installed"
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        executable = p.chromium.executable_path
    return None if _exists(executable) else "Playwright's Chromium isn't downloaded"


def _exists(path: str) -> bool:
    return Path(path).exists()


def latex_engine() -> str | None:
    from jobradar.resume.compile import engine

    command = engine()
    return Path(command[0]).name if command else None


def port_free(host: str, port: int) -> bool:
    from jobradar.web.server import _bindable

    return _bindable(host, port)


def _unset(names: list[str]) -> str:
    return f"{names[0]} isn't set" if len(names) == 1 else f"{', '.join(names)} aren't set"


@dataclass
class Probes:
    """Everything that looks outside the config files; tests swap in fakes."""

    check_key: Callable[[str, str], Awaitable[str | None]] = check_key
    smtp_login: Callable[[Settings], str | None] = smtp_login
    notion: Callable[[Settings], Awaitable[str | None]] = notion_check
    url: Callable[[str], Awaitable[str | None]] = url_check
    browser: Callable[[], Awaitable[str | None]] = browser_check
    latex: Callable[[], str | None] = latex_engine
    port_free: Callable[[str, int], bool] = port_free
    session_file: Path = SESSION_FILE
    spent_today: Callable[[Settings], float | None] = field(default=lambda s: None)


async def _llm(settings: Settings, probes: Probes, quick: bool) -> list[Check]:
    cfg = settings.config.llm
    checks = []
    if missing := settings.missing("llm"):
        provider = "groq" if missing[0].startswith("GROQ") else "gemini"
        checks.append(Check("AI key", "fail", _unset(missing),
                            f"Get a key at {KEY_URLS[provider]} and add `{missing[0]}=<key>` to "
                            ".env (or run `jobradar init`)."))  # fmt: skip
    elif quick:
        checks.append(Check("AI key", "ok", "set (not tried: --quick)"))
    else:
        for model in dict.fromkeys((cfg.extract_model, cfg.writer_model)):
            provider = model.split("/", 1)[0]
            secret = getattr(settings.secrets, f"{provider}_api_key", None)
            key = secret.get_secret_value() if secret is not None else ""
            if error := await probes.check_key(model, key):
                checks.append(
                    Check(
                        f"AI model {model}",
                        "fail",
                        error,
                        f"Check the key in .env, or get a new one at "
                        f"{KEY_URLS.get(provider, 'your provider')}.",
                    )
                )
            else:
                checks.append(Check(f"AI model {model}", "ok", "answers"))
    spent = probes.spent_today(settings)
    if spent is not None:
        share = spent / cfg.daily_budget_inr
        checks.append(
            Check(
                "AI spend today",
                "warn" if share >= 0.9 else "ok",
                f"₹{spent:.2f} of ₹{cfg.daily_budget_inr:g}",
                "AI work pauses at the limit until midnight; raise llm.daily_budget_inr for more."
                if share >= 0.9
                else "",
            )
        )
    return checks


def _profile(settings: Settings) -> Check:
    path = settings.config.matching.profile_path
    try:
        profile = load_profile(path)
    except ConfigError as e:
        return Check(
            "Profile",
            "fail",
            str(e).split(". ")[0],
            "Run `jobradar profile import <your resume>` (or `jobradar init`).",
        )
    if problems := resume_problems(profile):
        return Check("Profile", "fail", "; ".join(problems), f"Fix these in {path}.")
    if not (profile.get("experience") or profile.get("projects")):
        return Check(
            "Profile",
            "fail",
            "no experience or projects",
            f"Add at least one to {path}: matching and resumes are built from them.",
        )
    if str((profile.get("basics") or {}).get("name", "")) == "Your Name":
        return Check(
            "Profile",
            "warn",
            "still the example profile",
            "Run `jobradar profile import <your resume>`.",
        )
    return Check("Profile", "ok", str(path))


def _tools(probes: Probes) -> list[Check]:
    if name := probes.latex():
        return [Check("Resume PDFs", "ok", f"{name} installed")]
    return [Check("Resume PDFs", "warn", "no LaTeX engine, so resumes can't be built",
                  "Install Tectonic (https://tectonic-typesetting.github.io) or "
                  "`sudo apt install texlive-latex-extra`.")]  # fmt: skip


async def _browser(probes: Probes) -> Check:
    try:
        missing = await probes.browser()
    except Exception as e:  # a broken browser install is only a warning
        missing = f"Playwright didn't start: {e}"
    if missing is None:
        return Check("JavaScript pages", "ok", "Chromium installed")
    return Check(
        "JavaScript pages",
        "warn",
        f"{missing}: pages that need JavaScript are read from the post text only",
        "Optional: `uv sync --extra browser && uv run playwright install chromium`.",
    )


async def _optional_parts(settings: Settings, probes: Probes, quick: bool) -> list[Check]:
    cfg, checks = settings.config, []
    notify = cfg.notify
    # Email buttons and company replies quietly stay off without keys; these need them.
    uses_email = not notify.dry_run or cfg.sources.email_forward.enabled
    if not uses_email:
        checks.append(Check("Email", "off", "dry run: alerts are saved to data/alerts/"))
    elif missing := settings.missing("email"):
        checks.append(
            Check(
                "Email",
                "fail",
                _unset(missing),
                "Add them to .env (Gmail app password: "
                "https://myaccount.google.com/apppasswords), or run `jobradar init`.",
            )
        )
    elif quick:
        checks.append(Check("Email", "ok", "set (login not tried: --quick)"))
    elif error := probes.smtp_login(settings):
        checks.append(Check("Email", "fail", error, "Then try `jobradar alerts --test`."))
    else:
        checks.append(Check("Email", "ok", f"logs in as {settings.secrets.email_address}"))

    if not cfg.sources.telegram.enabled:
        checks.append(Check("Telegram", "off", "sources.telegram.enabled: false"))
    elif missing := settings.missing("telegram"):
        checks.append(
            Check(
                "Telegram",
                "fail",
                _unset(missing),
                "Get them at https://my.telegram.org (API development tools), add "
                "them to .env, then run `jobradar init`.",
            )
        )
    elif not probes.session_file.exists():
        checks.append(Check("Telegram", "fail", "not logged in", "Run `jobradar init`."))
    else:
        checks.append(Check("Telegram", "ok", f"{len(cfg.sources.telegram.chats)} chats"))

    if not cfg.notion.enabled:
        checks.append(Check("Notion", "off", "the dashboard is your tracker"))
    elif missing := settings.missing("notion"):
        checks.append(
            Check(
                "Notion",
                "fail",
                _unset(missing),
                "Add them to .env, or set notion.enabled: false.",
            )
        )
    elif quick:
        checks.append(Check("Notion", "ok", "set (not tried: --quick)"))
    elif error := await probes.notion(settings):
        checks.append(Check("Notion", "fail", error, "Check NOTION_TOKEN and NOTION_DATABASE_ID."))
    else:
        checks.append(Check("Notion", "ok", "database found"))
    return checks


async def _dashboard(settings: Settings, probes: Probes, quick: bool) -> list[Check]:
    web = settings.config.web
    if not web.enabled:
        return [Check("Dashboard", "off", "web.enabled: false")]
    if importlib.util.find_spec("fastapi") is None:
        return [Check("Dashboard", "warn", "not installed", "`uv sync --extra web`.")]
    address = f"http://{web.host}:{web.port}"
    checks = [
        Check("Dashboard", "ok", f"{address} is free")
        if probes.port_free(web.host, web.port)
        else Check(
            "Dashboard",
            "ok",
            f"{address} is in use (JobRadar running?); if not, the next free port is taken",
        )
    ]
    if web.url and not quick:
        if error := await probes.url(web.url):
            checks.append(
                Check(
                    "Phone address",
                    "warn",
                    f"{web.url}: {error}",
                    "Is Tailscale on? See docs/PHONE.md.",
                )
            )
        else:
            checks.append(Check("Phone address", "ok", web.url))
    return checks


async def run_checks(
    load: Callable[[], Settings], probes: Probes | None = None, quick: bool = False
) -> list[Check]:
    """Every check, in the order they're printed."""
    probes = probes or Probes()
    try:
        settings = load()
    except ConfigError as e:
        return [Check("Config", "fail", str(e), "Fix it, or run `jobradar init` to answer again.")]
    checks = [Check("Config", "ok", "config.yaml and .env load")]
    checks += await _llm(settings, probes, quick)
    checks.append(_profile(settings))
    checks += _tools(probes)
    checks.append(await _browser(probes))
    checks += await _optional_parts(settings, probes, quick)
    checks += await _dashboard(settings, probes, quick)
    return checks


def spent_today(settings: Settings) -> float | None:
    """Today's estimated AI spend from the database; None before the first run."""
    from jobradar import app as application
    from jobradar.db.repo import DEFAULT_DB_PATH

    if not DEFAULT_DB_PATH.exists():
        return None
    repo, _ = application.open_store()
    midnight = datetime.now(settings.config.notify.tz).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return repo.llm_spend_since(to_iso(midnight))


MARKS = {"ok": "✓", "warn": "!", "fail": "✗", "off": "·"}
