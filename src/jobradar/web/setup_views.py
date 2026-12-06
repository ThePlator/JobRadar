"""Data for the Setup and Profile pages, and their saves.

Setup is what `jobradar init` asks, on a page: the resume (read by the page's script), the
roles, year, degree and cities, and the starter boards. Keys are never typed into the browser:
the page says which `.env` line is missing. Saves reuse init's code (onboarding.py).
"""

from __future__ import annotations

import copy
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from jobradar import onboarding
from jobradar.config import AppConfig, Settings
from jobradar.sources.boards import starter
from jobradar.web.profile_form import (
    EDUCATION,
    NEW_BULLETS,
    SECTIONS,
    skills_text,
)

PROFILE_HEADER = (
    "# Edited on the JobRadar dashboard (Profile page). The ONLY source of resume facts:\n"
    "# JobRadar may rephrase these, never add to them. See profile.example.yaml for all keys.\n"
)


@dataclass
class SetupPage:
    has_profile: bool
    answers: onboarding.Answers
    roles: list[tuple[str, bool]]
    other_roles: str
    watching: int
    starter_now: int  # starter boards for the roles chosen now
    missing_keys: list[tuple[str, str]] = field(default_factory=list)  # (variable, where)


def setup_page(
    settings: Settings, config_file: Path, profile: dict[str, Any] | None, year: int
) -> SetupPage:
    raw = onboarding.read_yaml(config_file)
    answers = onboarding.defaults(raw, profile or {}, year)
    chosen = {r.casefold() for r in answers.roles}
    roles = [(r, r.casefold() in chosen) for r in onboarding.ROLES]
    other = [r for r in answers.roles if r not in onboarding.ROLES]
    missing = [
        (name, onboarding.KEY_URLS["groq" if name.startswith("GROQ") else "gemini"])
        for name in settings.missing("llm")
    ]
    return SetupPage(
        has_profile=profile is not None,
        answers=answers,
        roles=roles,
        other_roles=", ".join(other),
        watching=len(settings.config.sources.boards.companies),
        starter_now=len(starter.for_roles(answers.roles)),
        missing_keys=missing,
    )


def _first(fields: dict[str, list[str]], name: str) -> str:
    return (fields.get(name) or [""])[0].strip()


def save_preferences(
    page: SetupPage, fields: dict[str, list[str]], config_file: Path, profile_path: Path
) -> str:
    """Save the Setup form: config.yaml (a dated copy kept), the profile's target roles and,
    when asked, the starter boards. Returns what happened, for the page."""
    a = copy.deepcopy(page.answers)
    known = set(onboarding.ROLES)
    roles = [r for r in fields.get("role", []) if r in known]
    roles += onboarding.parse_roles(_first(fields, "other_roles"))
    a.roles = list(dict.fromkeys(roles)) or a.roles
    year = _first(fields, "year")
    if not (year.isdigit() and 1990 <= int(year) <= 2100):
        return "! Not saved: type your graduation year like 2026."
    a.graduation_year = int(year)
    a.degrees = [d.strip() for d in _first(fields, "degrees").split(",") if d.strip()]
    a.branch_strict = bool(_first(fields, "branch_strict"))
    a.locations = [c.strip() for c in _first(fields, "locations").split(",") if c.strip()]
    a.starter_boards = bool(_first(fields, "starter"))

    raw = onboarding.read_yaml(config_file)
    new = onboarding.apply_answers(raw, a)
    try:
        AppConfig.model_validate(new)
    except ValidationError as e:
        return f"! Not saved: {e.errors()[0]['msg']}"
    said = []
    if new != raw:
        backup = onboarding.write_config(config_file, new)
        said.append(f"Saved config.yaml (the old one is {backup})." if backup
                    else "Saved config.yaml.")  # fmt: skip
    if profile_path.is_file() and onboarding.set_roles(profile_path, a.roles):
        said.append("Saved your roles in profile.yaml.")
    if a.starter_boards:
        said.append(onboarding.add_starter_boards(config_file, a.roles).lstrip("✓! "))
    if not said:
        return "Nothing to change: these are your current answers."
    return " ".join(said) + " Restart jobradar run to use them."


def profile_view(profile: dict[str, Any]) -> dict[str, Any]:
    """The profile as the form shows it, with empty rows for adding one more."""
    basics: dict[str, Any] = b if isinstance(b := profile.get("basics"), dict) else {}
    links: dict[str, Any] = x if isinstance(x := basics.get("links"), dict) else {}
    education = [e for e in profile.get("education") or [] if isinstance(e, dict)]
    view: dict[str, Any] = {
        "basics": basics,
        "links": links,
        "summary": profile.get("summary") or "",
        "skills": skills_text(profile.get("skills")),
        "education": [*education, {}],
        "education_fields": EDUCATION,
    }
    for section in SECTIONS:
        items = []
        for item in [*(x for x in profile.get(section) or [] if isinstance(x, dict)), {}]:
            bullets = [b for b in item.get("bullets") or [] if isinstance(b, dict)]
            items.append({**item, "bullets": [*bullets, *([{}] * NEW_BULLETS)],
                          "is_new": not item})  # fmt: skip
        view[section] = items
    return view


def write_profile(path: Path, profile: dict[str, Any], stamp: str) -> str:
    """Write profile.yaml, the old one copied to profile.yaml.bak-<stamp> first."""
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    shutil.copyfile(path, backup)
    body = yaml.safe_dump(profile, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(PROFILE_HEADER + "\n" + body, encoding="utf-8")
    return backup.name
