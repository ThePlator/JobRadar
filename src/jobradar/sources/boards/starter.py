"""Starter company boards per role (starter.yaml), added to config.yaml as text.

A new user picks roles in `jobradar init` (or runs `jobradar boards starter <role>`), and the
boards for those roles go into `sources.boards` through the same comment-keeping editor as
`jobradar boards add`. Boards already there are skipped, so running it twice adds nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from importlib import resources

import yaml

from jobradar.sources.boards.config_edit import EditError, add_board

ROLE_KEYS = ["software", "backend", "frontend", "fullstack", "data", "ml", "devops", "mobile", "qa"]
# Words in a role's name -> its key ("Full Stack Developer" -> fullstack). First match wins.
_ROLE_WORDS = [
    (r"full[\s-]?stack", "fullstack"),
    (r"back[\s-]?end", "backend"),
    (r"front[\s-]?end|\bui\b|\bweb\b", "frontend"),
    (r"machine learning|\bml\b|\bai\b|deep learning|\bnlp\b|computer vision", "ml"),
    (r"\bdata\b|analytics|\bbi\b", "data"),
    (r"devops|\bsre\b|site reliability|platform|cloud|infrastructure", "devops"),
    (r"mobile|android|\bios\b|flutter|react native", "mobile"),
    (r"\bqa\b|\btest|quality|\bsdet\b", "qa"),
]
# freehire.me categories known to exist (config.example.yaml); other roles search everything.
FREEHIRE = {"backend": "backend", "fullstack": "fullstack", "data": "data_engineering"}


@dataclass(frozen=True)
class StarterBoard:
    name: str
    ats: str
    board: str
    roles: tuple[str, ...]


@cache
def load() -> tuple[StarterBoard, ...]:
    raw = yaml.safe_load(
        resources.files("jobradar.sources.boards").joinpath("starter.yaml").read_text("utf-8")
    )
    return tuple(
        StarterBoard(str(b["name"]), str(b["ats"]), str(b["board"]), tuple(b["roles"]))
        for b in raw["boards"]
    )


def role_key(role: str) -> str:
    """'Backend Engineer' -> 'backend'; a key is returned as is; anything else -> 'software'."""
    text = role.strip().casefold()
    if text in ROLE_KEYS:
        return text
    for pattern, key in _ROLE_WORDS:
        if re.search(pattern, text):
            return key
    return "software"


def for_roles(roles: list[str]) -> list[StarterBoard]:
    """The starter boards for any of these roles, in file order."""
    keys = {role_key(r) for r in roles} or {"software"}
    return [b for b in load() if keys & set(b.roles)]


def freehire_categories(roles: list[str]) -> list[str]:
    """freehire categories for the roles; empty (search every category) when any role has
    no known category, so nothing the user wants is filtered out."""
    keys = {role_key(r) for r in roles}
    if not keys or not keys <= FREEHIRE.keys():
        return []
    return sorted(FREEHIRE[k] for k in keys)


def ensure_boards_section(text: str) -> str:
    """config.yaml's text with a block `sources:` / `boards:` to add boards under."""
    lines = text.splitlines()
    if any(re.match(r"^sources:\s*[^\s#]", line) for line in lines):
        raise EditError("`sources:` is written on one line in config.yaml; edit it by hand")
    sources = next((i for i, line in enumerate(lines) if re.match(r"^sources:\s*(#.*)?$", line)),
                   None)  # fmt: skip
    if sources is None:
        return text.rstrip("\n") + ("\n\n" if text.strip() else "") + "sources:\n  boards:\n"
    end = next(
        (i for i in range(sources + 1, len(lines)) if lines[i] and not lines[i][0].isspace()
         and not lines[i].startswith("#")),
        len(lines),
    )  # fmt: skip
    if any(re.match(r"^\s+boards:", lines[i]) for i in range(sources + 1, end)):
        return text
    lines.insert(sources + 1, "  boards:")
    return "\n".join(lines) + "\n"


def add_starters(text: str, boards: list[StarterBoard]) -> tuple[str, list[str], list[str]]:
    """(new text, names added, names already there). Raises EditError when config.yaml's
    boards section can't be edited safely."""
    text = ensure_boards_section(text)
    added: list[str] = []
    already: list[str] = []
    for b in boards:
        try:
            text = add_board(text, b.ats, b.board, b.name)
        except EditError as e:
            if "already" not in str(e):
                raise
            already.append(b.name)
            continue
        added.append(b.name)
    return text, added, already
