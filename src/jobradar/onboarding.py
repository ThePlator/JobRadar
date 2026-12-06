"""`jobradar init`: a short guided setup that writes .env, config.yaml and profile.yaml.

Every question has a default (the current value when there is one), so running it again
changes only what the user changes. `--yes` takes every default without asking.

Files are edited carefully: .env line by line (comments stay); profile.yaml's one-line
`target_roles: [...]` in place; config.yaml is rewritten only when an answer changed it, after
asking, with a dated copy of the old file kept (YAML comments can't be carried over).
"""

from __future__ import annotations

import copy
import os
import re
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import ValidationError

from jobradar.config import AppConfig, LLMConfig
from jobradar.sources.boards import starter
from jobradar.sources.boards.config_edit import EditError

ROLES = [
    "Software Engineer",
    "Backend Engineer",
    "Frontend Developer",
    "Full Stack Developer",
    "Data Engineer",
    "Machine Learning Engineer",
    "DevOps Engineer",
    "Mobile Developer",
    "QA Engineer",
]
MODELS = {
    "gemini": (LLMConfig.model_fields["extract_model"].default,
               LLMConfig.model_fields["writer_model"].default),
    "groq": ("groq/llama-3.1-8b-instant", "groq/llama-3.3-70b-versatile"),
}  # fmt: skip
KEY_NAMES = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}
KEY_URLS = {"gemini": "https://aistudio.google.com/apikey", "groq": "https://console.groq.com/keys"}
CONFIG_HEADER = (
    "# Written by `jobradar init`; run it again to change these answers.\n"
    "# Every other setting has a default: see config.example.yaml for all of them.\n\n"
)


class Asker(Protocol):
    def text(self, question: str, default: str = "") -> str: ...
    def secret(self, question: str) -> str: ...
    def confirm(self, question: str, default: bool) -> bool: ...
    def say(self, line: str) -> None: ...


@dataclass
class Hooks:
    """The parts that talk to the outside world, swapped for fakes in tests."""

    check_key: Callable[[str, str], Awaitable[str | None]]  # (model, key) -> error or None
    import_profile: Callable[[str, Path], Awaitable[list[str]]]  # (resume path, out) -> report
    telegram_chats: Callable[[Asker], Awaitable[list[str | int]]]  # login, then pick chats
    test_email: Callable[[], str | None]  # error or None
    notion_check: Callable[[], Awaitable[str | None]]  # error or None


@dataclass
class Paths:
    config: Path
    env: Path
    profile: Path
    example_profile: Path
    example_env: Path


@dataclass
class Answers:
    provider: str = "gemini"
    roles: list[str] = field(default_factory=lambda: ["Software Engineer", "Backend Engineer"])
    graduation_year: int = 0
    degrees: list[str] = field(default_factory=lambda: ["B.Tech", "BE"])
    branch_strict: bool = False
    locations: list[str] = field(default_factory=list)
    # None: leave that part as it is
    telegram_chats: list[str | int] | None = None
    email: bool | None = None
    notion: bool | None = None
    starter_boards: bool = False  # add the starter company boards for the roles


# ---- files ------------------------------------------------------------------------------


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.lstrip().startswith("#"):
                values[key.strip()] = value.strip().strip("'\"")
    return values


def set_env(path: Path, values: dict[str, str]) -> None:
    """Set KEY=value lines in .env, keeping every other line and comment; owner-only access."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    todo = dict(values)
    for i, line in enumerate(lines):
        key = line.partition("=")[0].strip()
        if "=" in line and key in todo:
            lines[i] = f"{key}={todo.pop(key)}"
    lines += [f"{k}={v}" for k, v in todo.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _get(raw: dict[str, Any], dotted: str, default: Any = None) -> Any:
    node: Any = raw
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def _set(raw: dict[str, Any], dotted: str, value: Any) -> None:
    *parents, last = dotted.split(".")
    node = raw
    for part in parents:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[last] = value


def defaults(raw: dict[str, Any], profile: dict[str, Any], this_year: int) -> Answers:
    """Current answers from config.yaml and profile.yaml, with sensible fallbacks."""
    a = Answers(graduation_year=this_year)
    model = str(_get(raw, "llm.extract_model", MODELS["gemini"][0]))
    a.provider = "groq" if model.startswith("groq/") else "gemini"
    roles = _get(profile, "preferences.target_roles")
    if isinstance(roles, list) and roles:
        a.roles = [str(r) for r in roles]
    education = profile.get("education")
    first = education[0] if isinstance(education, list) and education else {}
    first = first if isinstance(first, dict) else {}
    years = _get(raw, "filters.batch_years")
    if isinstance(years, list) and years:
        a.graduation_year = max(int(y) for y in years)
    elif isinstance(first.get("graduation_year"), int):
        a.graduation_year = first["graduation_year"]
    degrees = _get(raw, "filters.degrees")
    if isinstance(degrees, list):
        a.degrees = [str(d) for d in degrees]
    elif first.get("degree"):
        a.degrees = [str(first["degree"])]
    a.branch_strict = bool(_get(raw, "matching.branch_strict", False))
    a.starter_boards = not _effective(raw).sources.boards.companies
    locations = _get(raw, "filters.locations")
    if isinstance(locations, list):
        a.locations = [str(x) for x in locations]
    elif city := str(_get(profile, "basics.location", "") or "").split(",")[0].strip():
        a.locations = [city, "Remote"]
    return a


def _effective(raw: dict[str, Any]) -> AppConfig:
    try:
        return AppConfig.model_validate(raw)
    except ValidationError:
        return AppConfig.model_validate({})


def apply_answers(raw: dict[str, Any], a: Answers) -> dict[str, Any]:
    """config.yaml's mapping with the answers set. A key is written only when the answer
    differs from what JobRadar uses now, so taking every default changes nothing."""
    new = copy.deepcopy(raw)
    now = _effective(raw)

    def put(dotted: str, value: Any, current: Any) -> None:
        if value != current:
            _set(new, dotted, value)

    if now.llm.extract_model.split("/")[0] != a.provider:
        _set(new, "llm.extract_model", MODELS[a.provider][0])
        _set(new, "llm.writer_model", MODELS[a.provider][1])
    years = now.filters.batch_years
    if not years or a.graduation_year != max(years):
        _set(new, "filters.batch_years", [a.graduation_year - 1, a.graduation_year])
    put("filters.degrees", a.degrees, now.filters.degrees)
    put("filters.locations", a.locations, now.filters.locations)
    put("matching.branch_strict", a.branch_strict, now.matching.branch_strict)
    if a.telegram_chats is not None:
        put("sources.telegram.enabled", bool(a.telegram_chats), now.sources.telegram.enabled)
        if a.telegram_chats:
            put("sources.telegram.chats", a.telegram_chats, now.sources.telegram.chats)
    if a.email is not None:
        put("notify.dry_run", not a.email, now.notify.dry_run)
    if a.notion is not None:
        put("notion.enabled", a.notion, now.notion.enabled)
    if a.starter_boards:
        # Every category: freehire's own are narrow (India junior postings in 2 days: 1,088
        # in all, 19 for backend and full stack), and matching already decides what fits.
        put("sources.freehire.enabled", True, now.sources.freehire.enabled)
    return new


_ROLES_LINE = re.compile(r"^(?P<lead>[ \t]+target_roles:[ \t]*)\[[^\]\n]*\](?P<tail>.*)$", re.M)


def set_roles(path: Path, roles: list[str]) -> bool:
    """Put the roles in profile.yaml's `preferences.target_roles`; True when it changed.
    A one-line list is replaced in place; with no `preferences:` the section is appended."""
    text = path.read_text(encoding="utf-8")
    profile = yaml.safe_load(text) or {}
    if _get(profile, "preferences.target_roles") == roles:
        return False
    flow = yaml.safe_dump(roles, default_flow_style=True, width=1000).strip()
    if found := _ROLES_LINE.search(text):
        text = text[: found.start()] + found["lead"] + flow + found["tail"] + text[found.end() :]
    elif "preferences" not in profile:
        text = text.rstrip("\n") + f"\n\npreferences:\n  target_roles: {flow}\n"
    else:
        _set(profile, "preferences.target_roles", roles)
        shutil.copyfile(path, path.with_name(f"{path.name}.bak-{_stamp()}"))
        text = yaml.safe_dump(profile, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(text, encoding="utf-8")
    return True


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _split(text: str) -> list[str]:
    return [p.strip() for p in text.split(",") if p.strip()]


def parse_roles(text: str) -> list[str]:
    """'1, 2, Embedded Engineer' -> the 1st and 2nd of ROLES, plus the typed name."""
    roles = []
    for part in _split(text):
        if part.isdigit() and 1 <= int(part) <= len(ROLES):
            roles.append(ROLES[int(part) - 1])
        elif not part.isdigit():
            roles.append(part)
    return list(dict.fromkeys(roles))


# ---- the conversation -------------------------------------------------------------------


async def _llm_key(paths: Paths, ask: Asker, hooks: Hooks, a: Answers, yes: bool) -> None:
    env = read_env(paths.env)
    if not yes:
        choice = ask.text("AI provider: gemini (free tier) or groq", a.provider).casefold()
        a.provider = choice if choice in MODELS else a.provider
    name = KEY_NAMES[a.provider]
    saved = env.get(name) or os.environ.get(name, "")
    if yes:
        if not saved:
            ask.say(f"! No {name} yet: get one at {KEY_URLS[a.provider]} and add it to .env.")
        return
    if saved and ask.confirm(f"Keep the saved {name}?", True):
        return
    for _ in range(3):
        key = ask.secret(f"{name} (from {KEY_URLS[a.provider]}; blank to skip)").strip()
        if not key:
            ask.say(f"! Skipped: add {name} to .env before `jobradar run`.")
            return
        if error := await hooks.check_key(MODELS[a.provider][0], key):
            ask.say(f"✗ That key didn't work: {error}")
            continue
        set_env(paths.env, {name: key})
        ask.say(f"✓ {name} works and is saved in .env")
        return


async def _profile(paths: Paths, ask: Asker, hooks: Hooks, yes: bool) -> None:
    exists = paths.profile.is_file()
    question = (
        "Resume to import again (PDF, .txt or .md; blank keeps your profile)"
        if exists
        else "Your resume, to make your profile from (PDF, .txt or .md; blank to fill it in "
        "by hand)"
    )
    resume = "" if yes else ask.text(question, "")
    if resume:
        try:
            for line in await hooks.import_profile(resume.strip().strip("'\""), paths.profile):
                ask.say(line)
            return
        except Exception as e:  # reported and setup goes on; nothing is lost
            ask.say(f"✗ Import failed: {e}")
    if not exists and paths.example_profile.is_file():
        paths.profile.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(paths.example_profile, paths.profile)
        ask.say(f"+ {paths.profile} made from the example: replace it with your own facts")


def _questions(ask: Asker, a: Answers) -> None:
    ask.say("Roles you want: " + ", ".join(f"{i}. {r}" for i, r in enumerate(ROLES, 1)))
    a.roles = parse_roles(ask.text("Pick numbers or type names, comma separated",
                                   ", ".join(a.roles))) or a.roles  # fmt: skip
    while True:
        year = ask.text("Graduation year", str(a.graduation_year)).strip()
        if year.isdigit() and 1990 <= int(year) <= 2100:
            a.graduation_year = int(year)
            break
        ask.say("Type a year like 2026.")
    a.degrees = _split(ask.text("Your degree (and others to accept)", ", ".join(a.degrees)))
    a.branch_strict = ask.confirm(
        "Hide jobs open only to CSE/IT branches (yes if your branch is neither)?", a.branch_strict
    )
    a.locations = _split(
        ask.text("Cities you'd work in, plus Remote (blank: anywhere)", ", ".join(a.locations))
    )
    count = len(starter.for_roles(a.roles))
    a.starter_boards = ask.confirm(
        f"Watch {count} company job boards that hire for these roles, plus freehire.me's search?",
        a.starter_boards,
    )


async def _add_ons(paths: Paths, ask: Asker, hooks: Hooks, a: Answers, raw: dict[str, Any]) -> None:
    env = read_env(paths.env)
    now = _effective(raw)
    email_on = not now.notify.dry_run
    if ask.confirm("Email you strong matches and a daily digest?", email_on):
        address = ask.text("Your email address", env.get("EMAIL_ADDRESS", ""))
        values = {"EMAIL_ADDRESS": address}
        if not env.get("EMAIL_APP_PASSWORD") or not ask.confirm("Keep the saved app password?",
                                                                True):  # fmt: skip
            values["EMAIL_APP_PASSWORD"] = ask.secret(
                "App password (Gmail: https://myaccount.google.com/apppasswords)"
            ).replace(" ", "")
        set_env(paths.env, values)
        error = hooks.test_email()
        ask.say(f"✗ Test email not sent: {error}" if error else "✓ Test email sent")
        a.email = error is None
    else:
        a.email = False if email_on else None

    telegram_on = now.sources.telegram.enabled
    if ask.confirm("Read Telegram job channels?", telegram_on):
        if not (env.get("TG_API_ID") and env.get("TG_API_HASH")):
            ask.say("Get these at https://my.telegram.org, then API development tools.")
            set_env(paths.env, {"TG_API_ID": ask.text("TG_API_ID", "").strip(),
                                "TG_API_HASH": ask.secret("TG_API_HASH").strip()})  # fmt: skip
        try:
            a.telegram_chats = await hooks.telegram_chats(ask)
        except Exception as e:  # reported; Telegram stays as it was
            ask.say(f"✗ Telegram not set up: {e}")
    elif telegram_on:
        a.telegram_chats = []

    notion_on = now.notion.enabled and bool(env.get("NOTION_TOKEN"))
    if ask.confirm("Also track jobs in Notion (the dashboard already does)?", notion_on):
        if not (env.get("NOTION_TOKEN") and env.get("NOTION_DATABASE_ID")):
            token = ask.secret("NOTION_TOKEN").strip()
            database = ask.text("NOTION_DATABASE_ID (32 characters, from the database link)")
            set_env(paths.env, {"NOTION_TOKEN": token, "NOTION_DATABASE_ID": database.strip()})
        error = await hooks.notion_check()
        ask.say(f"✗ Notion: {error}" if error else "✓ Notion database found")
        a.notion = error is None
    elif now.notion.enabled:
        a.notion = False  # also quiets the "Notion is off: add keys" warning for new users


def _save_config(paths: Paths, ask: Asker, raw: dict[str, Any], new: dict[str, Any],
                 yes: bool) -> bool:  # fmt: skip
    """Write the answers; False when they weren't saved (invalid, or the user said no)."""
    try:
        AppConfig.model_validate(new)
    except ValidationError as e:
        ask.say(f"✗ config.yaml not changed, an answer isn't valid: {e.errors()[0]['msg']}")
        return False
    if not paths.config.is_file():
        write_config(paths.config, new)
        ask.say(f"+ wrote {paths.config}")
        return True
    if new == raw:
        ask.say(f"✓ {paths.config} already has these answers")
        return True
    if not yes and not ask.confirm(
        f"Save the changes to {paths.config}? Its comments aren't kept; the old file is "
        "kept as a dated .bak copy",
        True,
    ):
        ask.say("config.yaml not changed.")
        return False
    backup = write_config(paths.config, new)
    ask.say(f"✓ saved {paths.config} (old one: {backup})")
    return True


async def guided_setup(
    paths: Paths, ask: Asker, hooks: Hooks, yes: bool = False, this_year: int | None = None
) -> Answers:
    """The whole `jobradar init` conversation. Returns the answers used."""
    if not paths.env.is_file():
        if paths.example_env.is_file():
            shutil.copyfile(paths.example_env, paths.env)
        set_env(paths.env, {})
    raw = read_yaml(paths.config)
    a = defaults(raw, read_yaml(paths.profile), this_year or datetime.now().year)

    await _llm_key(paths, ask, hooks, a, yes)
    await _profile(paths, ask, hooks, yes)
    a = _carry(a, defaults(raw, read_yaml(paths.profile), this_year or datetime.now().year))
    if not yes:
        _questions(ask, a)
        await _add_ons(paths, ask, hooks, a, raw)
    saved = _save_config(paths, ask, raw, apply_answers(raw, a), yes)
    if saved and a.starter_boards:
        ask.say(add_starter_boards(paths.config, a.roles))
    if paths.profile.is_file() and set_roles(paths.profile, a.roles):
        ask.say(f"✓ target roles saved in {paths.profile}")
    return a


def add_starter_boards(config: Path, roles: list[str]) -> str:
    """Add the starter boards for these roles to config.yaml; what happened, for the user."""
    text = config.read_text(encoding="utf-8")
    try:
        new, added, _ = starter.add_starters(text, starter.for_roles(roles))
    except EditError as e:
        return f"! Starter boards not added: {e}. `jobradar boards starter` tries again."
    try:
        AppConfig.model_validate(yaml.safe_load(new))
    except ValidationError as e:
        return f"! Starter boards not added: {e.errors()[0]['msg']}"
    if not added:
        return "✓ you already watch the starter boards for these roles"
    config.write_text(new, encoding="utf-8")
    return f"✓ watching {len(added)} company boards (`jobradar boards` lists them)"


def write_config(path: Path, new: dict[str, Any]) -> str | None:
    """Write config.yaml (the old one copied to a dated .bak first); the copy's name."""
    body = CONFIG_HEADER + yaml.safe_dump(new, sort_keys=False, allow_unicode=True, width=100)
    backup = None
    if path.is_file():
        backup = path.with_name(f"{path.name}.bak-{_stamp()}")
        shutil.copyfile(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return backup.name if backup else None


def _carry(before: Answers, after: Answers) -> Answers:
    """Defaults again after an import (new degree, city, year), keeping the chosen provider."""
    after.provider = before.provider
    return after
