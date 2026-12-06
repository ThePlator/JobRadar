"""The Profile page's form, to and from profile.yaml.

Field names: `b_name`, `link_github`, `summary`, `skills` (one "group: a, b" per line),
`edu-0-degree`, `exp-0-title`, `exp-0-b-1-text`, `prj-0-name`, ... Each experience, project
and bullet carries its id in a hidden field, so editing keeps the ids (and every key the form
doesn't show, such as `answers` or a bullet's own notes). New items and bullets get ids here;
a bullet or item left empty, or ticked "remove", is dropped.
"""

from __future__ import annotations

import copy
import re
from typing import Any

BASICS = ["name", "headline", "email", "phone", "location"]
LINKS = ["github", "linkedin", "portfolio"]
EDUCATION = ["degree", "branch", "school", "location", "years", "graduation_year", "cgpa"]
EXPERIENCE = ["title", "company", "location", "dates"]
PROJECT = ["name", "url", "dates", "stack", "context"]
SECTIONS = {"experience": ("exp", EXPERIENCE), "projects": ("prj", PROJECT)}
NEW_BULLETS = 2  # empty bullet boxes under each item, for adding


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")[:40] or "item"


def _ids(profile: dict[str, Any]) -> set[str]:
    seen = set()
    for section in SECTIONS:
        for item in profile.get(section) or []:
            if isinstance(item, dict):
                seen.add(str(item.get("id", "")))
                seen |= {str(b.get("id", "")) for b in item.get("bullets") or []
                         if isinstance(b, dict)}  # fmt: skip
    return seen - {""}


def _new_id(base: str, taken: set[str]) -> str:
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1
    taken.add(candidate)
    return candidate


def _number(text: str) -> int | float | str:
    try:
        number = float(text)
    except ValueError:
        return text
    return int(number) if number.is_integer() and "." not in text else number


def _split(text: str) -> list[str]:
    """Comma-separated names; a comma inside brackets stays ("ML (training, evaluation)")."""
    parts, depth, current = [], 0, ""
    for ch in text:
        depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(ch, 0)
        if ch == "," and depth <= 0:
            parts.append(current)
            current, depth = "", 0
        else:
            current += ch
    parts.append(current)
    return [p.strip() for p in parts if p.strip()]


def skills_text(skills: Any) -> str:
    """profile.yaml's skills as the form shows them: one 'group: a, b' per line."""
    if isinstance(skills, dict):
        return "\n".join(f"{g}: {', '.join(str(s) for s in v or [])}" for g, v in skills.items())
    if isinstance(skills, list):
        return ", ".join(str(s) for s in skills)
    return ""


def _skills(text: str) -> dict[str, list[str]] | list[str]:
    groups: dict[str, list[str]] = {}
    flat: list[str] = []
    for line in text.splitlines():
        group, sep, names = line.partition(":")
        if sep and group.strip() and " " not in group.strip():
            groups.setdefault(group.strip(), []).extend(_split(names))
        else:
            flat += _split(line)
    if flat:
        groups.setdefault("additional", []).extend(flat)
    return groups


def _indexes(fields: dict[str, list[str]], prefix: str) -> list[int]:
    found = {int(m[1]) for k in fields if (m := re.match(rf"^{prefix}-(\d+)-", k))}
    return sorted(found)


def _one(fields: dict[str, list[str]], name: str) -> str:
    return (fields.get(name) or [""])[0].strip()


def _bullets(fields: dict[str, list[str]], key: str, original: list[Any], prefix: str,
             taken: set[str]) -> list[dict[str, Any]]:  # fmt: skip
    by_id = {str(b.get("id")): b for b in original if isinstance(b, dict)}
    bullets: list[dict[str, Any]] = []
    for j in _indexes(fields, f"{key}-b"):
        text = " ".join(_one(fields, f"{key}-b-{j}-text").split())
        if not text:
            continue
        bid = _one(fields, f"{key}-b-{j}-id")
        bullet = copy.deepcopy(by_id[bid]) if bid in by_id else {}
        if bid not in by_id:
            n = len(bullets) + 1
            while f"{prefix}-{n}" in taken:  # the next free number: el-5 after el-4
                n += 1
            bid = _new_id(f"{prefix}-{n}", taken)
        bullet.update({"id": bid, "text": text,
                       "tags": _split(_one(fields, f"{key}-b-{j}-tags"))})  # fmt: skip
        if not bullet["tags"]:
            del bullet["tags"]
        bullets.append(bullet)
    return bullets


def _section(fields: dict[str, list[str]], original: list[Any], section: str,
             taken: set[str]) -> list[dict[str, Any]]:  # fmt: skip
    short, names = SECTIONS[section]
    by_id = {str(x.get("id")): x for x in original if isinstance(x, dict)}
    items = []
    for i in _indexes(fields, short):
        key = f"{short}-{i}"
        if _one(fields, f"{key}-remove"):
            continue
        values = {n: _one(fields, f"{key}-{n}") for n in names}
        iid = _one(fields, f"{key}-id")
        item = copy.deepcopy(by_id[iid]) if iid in by_id else {}
        bullets_before = item.get("bullets") or []
        if iid not in by_id:
            if not any(values.values()) and not any(
                _one(fields, k) for k in fields if k.startswith(f"{key}-b-") and k.endswith("-text")
            ):
                continue  # the empty "add one" item
            label = values.get("company") or values.get("name") or "item"
            iid = _new_id(f"exp-{_slug(label)}" if short == "exp" else _slug(label), taken)
        item["id"] = iid
        for n in names:
            if values[n]:
                item[n] = values[n]
            else:
                item.pop(n, None)
        if short == "prj":
            tags = _split(_one(fields, f"{key}-tags"))
            if tags:
                item["tags"] = tags
            else:
                item.pop("tags", None)
            if _one(fields, f"{key}-primary"):
                item["primary"] = True
            else:
                item.pop("primary", None)
        if _one(fields, f"{key}-on_resume"):
            item.pop("on_resume", None)
        else:
            item["on_resume"] = False
        prefix = "".join(w[0] for w in _slug(item.get("company") or item.get("name") or "x")
                         .split("-"))[:3] or "x"  # fmt: skip
        item["bullets"] = _bullets(fields, key, bullets_before, prefix, taken)
        items.append(item)
    return items


def profile_from_form(original: dict[str, Any], fields: dict[str, list[str]]) -> dict[str, Any]:
    """profile.yaml's new content: the form's fields over the original, everything the form
    doesn't show kept as it was."""
    profile = copy.deepcopy(original)
    basics: dict[str, Any] = b if isinstance(b := profile.get("basics"), dict) else {}
    for n in BASICS:
        if value := _one(fields, f"b_{n}"):
            basics[n] = value
        else:
            basics.pop(n, None)
    links: dict[str, Any] = x if isinstance(x := basics.get("links"), dict) else {}
    for n in LINKS:
        if value := _one(fields, f"link_{n}"):
            links[n] = value
        else:
            links.pop(n, None)
    if links:
        basics["links"] = links
    else:
        basics.pop("links", None)
    profile["basics"] = basics

    if summary := " ".join(_one(fields, "summary").split()):
        profile["summary"] = summary
    else:
        profile.pop("summary", None)

    education = []
    old_education = [e for e in original.get("education") or [] if isinstance(e, dict)]
    for i in _indexes(fields, "edu"):
        if _one(fields, f"edu-{i}-remove"):
            continue
        entry = copy.deepcopy(old_education[i]) if i < len(old_education) else {}
        for n in EDUCATION:
            value = _one(fields, f"edu-{i}-{n}")
            if not value:
                entry.pop(n, None)
            else:
                entry[n] = _number(value) if n in ("graduation_year", "cgpa") else value
        if entry:
            education.append(entry)
    _put(profile, "education", education)

    _put(profile, "skills", _skills(_one(fields, "skills")))
    taken = _ids(original)
    for section in SECTIONS:
        old = [x for x in original.get(section) or [] if isinstance(x, dict)]
        _put(profile, section, _section(fields, old, section, taken))
    return profile


def _put(profile: dict[str, Any], key: str, value: Any) -> None:
    if value:
        profile[key] = value
    else:
        profile.pop(key, None)
