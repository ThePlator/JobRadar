"""`jobradar profile import`: a first profile.yaml from the user's own resume.

1. The resume's text is read here (pypdf for PDFs).
2. Name, email, phone and links are taken out by rules and removed from the text, so the
   provider never sees them (they go straight into `basics`).
3. One writer-model call turns the rest into the profile's shape.
4. Code checks the answer against the resume text: a bullet, summary, skill, CGPA or year the
   resume doesn't support is dropped and listed, never kept. Ids are made here, so they're
   unique by construction.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from jobradar.llm import LLM, SchemaError, load_prompt
from jobradar.providers.skills_rule import skill_key
from jobradar.resume.render import strip_marks
from jobradar.resume.validate import keys_in, new_claims, numbers, vocabulary

TEXT_SUFFIXES = {".txt", ".md"}
SUFFIXES = {".pdf", *TEXT_SUFFIXES}

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w/])(?:\+?\d{1,3}[\s-]?)?(?:\(?\d{3,5}\)?[\s-]?){1,3}\d{3,5}(?!\w)")
_URL = re.compile(
    r"(?:https?://|www\.)\S+|\b(?:github\.com|linkedin\.com|gitlab\.com)/\S+", re.IGNORECASE
)
_NAME_LINE = re.compile(r"^[A-Za-z][A-Za-z.'-]*(?:\s+[A-Za-z][A-Za-z.'-]*){0,3}$")
_TITLE_LINE = re.compile(r"^(?:resume|r[eé]sum[eé]|curriculum vitae|cv|bio-?data)$", re.IGNORECASE)
_EM_DASH = re.compile(r"\s*(?:—|---)\s*")


class ImportFailed(Exception):
    """The resume couldn't be read or turned into a profile; the message says what to do."""


# ---- what the model returns -------------------------------------------------------------


class DraftBullet(BaseModel):
    text: str
    tags: list[str] = Field(default_factory=list)


class DraftEducation(BaseModel):
    degree: str = ""
    branch: str = ""
    school: str = ""
    location: str = ""
    years: str = ""
    graduation_year: int | None = None
    cgpa: float | None = None


class DraftExperience(BaseModel):
    title: str = ""
    company: str = ""
    location: str = ""
    dates: str = ""
    bullets: list[DraftBullet] = Field(default_factory=list)


class DraftProject(BaseModel):
    name: str = ""
    dates: str = ""
    stack: str = ""
    context: str = ""
    tags: list[str] = Field(default_factory=list)
    bullets: list[DraftBullet] = Field(default_factory=list)


class ProfileDraft(BaseModel):
    headline: str = ""
    location: str = ""
    summary: str = ""
    education: list[DraftEducation] = Field(default_factory=list)
    skills: dict[str, list[str]] = Field(default_factory=dict)
    experience: list[DraftExperience] = Field(default_factory=list)
    projects: list[DraftProject] = Field(default_factory=list)


# ---- reading and redacting --------------------------------------------------------------


MAX_BYTES = 5 * 1024 * 1024


def read_resume(path: Path) -> str:
    """The resume's text. Raises ImportFailed for a missing, unsupported or image-only file."""
    if not path.is_file():
        raise ImportFailed(f"{path} not found.")
    return resume_text(path.name, path.read_bytes())


def resume_text(name: str, data: bytes) -> str:
    """The text of a resume file's bytes (read in memory, never saved). Raises ImportFailed."""
    suffix = Path(name).suffix.lower()
    if suffix not in SUFFIXES:
        raise ImportFailed(f"{name}: use a PDF, .txt or .md file (save a Word file as PDF first).")
    if len(data) > MAX_BYTES:
        raise ImportFailed(f"{name} is over 5 MB; a resume PDF is usually under 1 MB.")
    if suffix in TEXT_SUFFIXES:
        text = data.decode("utf-8", errors="replace")
    else:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        if not data.startswith(b"%PDF"):
            raise ImportFailed(f"{name} isn't a PDF file.")
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except (PdfReadError, OSError, ValueError) as e:
            raise ImportFailed(f"{name} could not be read as a PDF: {e}") from None
    if len(text.split()) < 30:
        raise ImportFailed(
            f"{name} has almost no text (a scanned image?). Export your resume as a text "
            "PDF from Word or Google Docs, or save it as .txt, and try again."
        )
    return text


@dataclass
class Basics:
    name: str = ""
    email: str = ""
    phone: str = ""
    links: dict[str, str] = field(default_factory=dict)


def _link_name(url: str) -> str:
    lowered = url.casefold()
    for site in ("github", "linkedin", "gitlab", "leetcode"):
        if site in lowered:
            return site
    return "portfolio"


def split_basics(text: str) -> tuple[Basics, str]:
    """Name, email, phone and links from the resume, and the text with all of them removed."""
    basics = Basics()
    if emails := _EMAIL.findall(text):
        basics.email = emails[0]
    for url in _URL.findall(text):
        url = url.rstrip(".,;)|")
        full = url if url.casefold().startswith("http") else f"https://{url}"
        basics.links.setdefault(_link_name(url), full)
    redacted = _URL.sub(" ", _EMAIL.sub(" ", text))
    for match in _PHONE.finditer(redacted):
        digits = re.sub(r"\D", "", match.group())
        if 10 <= len(digits) <= 13 and not re.fullmatch(r"(?:19|20)\d{2}(?:19|20)\d{2}", digits):
            basics.phone = basics.phone or match.group().strip()
            redacted = redacted.replace(match.group(), " ")
    for line in redacted.splitlines():
        line = line.strip()
        if not line or _TITLE_LINE.match(line):
            continue
        if _NAME_LINE.match(line):  # the first real line, when it looks like a name
            basics.name = line.title() if line.isupper() else line
        break
    if basics.name:
        for part in [basics.name, *basics.name.split()]:
            if len(part) > 2:
                redacted = re.sub(re.escape(part), " ", redacted, flags=re.IGNORECASE)
    return basics, redacted


# ---- checking the draft against the resume ----------------------------------------------


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")[:40] or "item"


def _clean(text: str) -> str:
    text = _EM_DASH.sub(", ", " ".join(text.split()))
    return text if text.count("**") % 2 == 0 else strip_marks(text)


def _tags(tags: list[str]) -> list[str]:
    return list(dict.fromkeys(t for t in (_slug(t) for t in tags) if t != "item"))[:6]


def _in(source: str, text: str) -> bool:
    return " ".join(text.casefold().split()) in source


@dataclass
class Imported:
    profile: dict[str, Any]
    dropped: list[str] = field(default_factory=list)

    @property
    def bullets(self) -> int:
        return sum(
            len(item["bullets"])
            for section in ("experience", "projects")
            for item in self.profile.get(section, [])
        )


class _Ids:
    def __init__(self) -> None:
        self.seen: set[str] = set()

    def new(self, base: str) -> str:
        candidate, n = base, 2
        while candidate in self.seen:
            candidate, n = f"{base}-{n}", n + 1
        self.seen.add(candidate)
        return candidate


def ground(draft: ProfileDraft, basics: Basics, source: str) -> Imported:
    """The profile.yaml content the resume supports; everything else is listed as dropped."""
    flat = " ".join(strip_marks(source).casefold().split())
    dropped: list[str] = []
    ids = _Ids()
    draft_dict = draft.model_dump()
    vocab = vocabulary(draft_dict)

    def bullets(owner: str, prefix: str, items: list[DraftBullet]) -> list[dict[str, Any]]:
        kept: list[dict[str, Any]] = []
        for b in items:
            text = _clean(b.text)
            if not text:
                continue
            if problems := new_claims(text, source, vocab, []):
                dropped.append(f"{owner}: {strip_marks(text)[:80]!r} ({'; '.join(problems)})")
                continue
            kept.append({"id": ids.new(f"{prefix}-{len(kept) + 1}"), "text": text,
                         "tags": _tags(b.tags)})  # fmt: skip
        return kept

    profile: dict[str, Any] = {
        "basics": {
            "name": basics.name or "Your Name",
            "headline": _clean(draft.headline),
            "email": basics.email,
            "phone": basics.phone,
            "location": draft.location.strip(),
            "links": basics.links,
        }
    }

    summary = _clean(draft.summary)
    if summary and (problems := new_claims(summary, source, vocab, [])):
        dropped.append(f"summary ({'; '.join(problems)})")
        summary = ""
    if summary:
        profile["summary"] = summary

    education = []
    for e in draft.education:
        entry: dict[str, Any] = {k: v.strip() for k, v in e.model_dump().items()
                                 if isinstance(v, str) and v.strip()}  # fmt: skip
        if e.graduation_year is not None:
            if str(e.graduation_year) in numbers(source):
                entry["graduation_year"] = e.graduation_year
            else:
                dropped.append(f"education: graduation year {e.graduation_year} not in the resume")
        if e.cgpa is not None:
            if numbers(f"{e.cgpa:g}") <= numbers(source):
                entry["cgpa"] = e.cgpa
            else:
                dropped.append(f"education: CGPA {e.cgpa:g} not in the resume")
        if entry:
            education.append(entry)
    if education:
        profile["education"] = education

    source_keys = keys_in(source)
    skills: dict[str, list[str]] = {}
    for group, names in draft.skills.items():
        kept_names = []
        for name in dict.fromkeys(n.strip() for n in names if n.strip()):
            if skill_key(name) in source_keys or _in(flat, name):
                kept_names.append(name)
            else:
                dropped.append(f"skill {name!r}: not in the resume")
        if kept_names:
            skills[_slug(group).replace("-", "_")] = kept_names
    if skills:
        profile["skills"] = skills

    experience = []
    for x in draft.experience:
        if not x.company.strip() or not _in(flat, x.company):
            dropped.append(f"experience {x.title} at {x.company!r}: company not in the resume")
            continue
        slug = _slug(x.company)
        prefix = "".join(w[0] for w in slug.split("-"))[:3] or "x"
        entry = {"id": ids.new(f"exp-{slug}"), "title": x.title.strip(),
                 "company": x.company.strip(), "location": x.location.strip(),
                 "dates": x.dates.strip()}  # fmt: skip
        entry = {k: v for k, v in entry.items() if v}
        entry["bullets"] = bullets(f"{x.company}", prefix, x.bullets)
        experience.append(entry)
    if experience:
        profile["experience"] = experience

    projects = []
    for p in draft.projects:
        if not p.name.strip():
            continue
        slug = _slug(p.name)
        stack = ", ".join(
            s
            for s in (s.strip() for s in p.stack.split(","))
            if s and (skill_key(s) in source_keys or _in(flat, s))
        )
        entry = {"id": ids.new(slug), "name": p.name.strip(), "dates": p.dates.strip(),
                 "stack": stack, "context": p.context.strip()}  # fmt: skip
        entry = {k: v for k, v in entry.items() if v}
        entry["tags"] = _tags(p.tags)
        prefix = "".join(w[0] for w in slug.split("-"))[:3] or "p"
        entry["bullets"] = bullets(p.name, prefix, p.bullets)
        projects.append(entry)
    if projects:
        profile["projects"] = projects

    return Imported(profile, dropped)


# ---- the whole import -------------------------------------------------------------------


async def import_resume(path: Path, llm: LLM, model: str) -> Imported:
    """Read, redact, ask the model once, check the answer. Raises ImportFailed."""
    return await import_text(read_resume(path), llm, model)


async def import_text(text: str, llm: LLM, model: str) -> Imported:
    """The profile a resume's text supports (see the module notes). Raises ImportFailed."""
    basics, redacted = split_basics(text)
    try:
        draft = await llm.structured(
            model, load_prompt("profile_import"), ProfileDraft, resume=redacted
        )
    except SchemaError as e:
        raise ImportFailed(f"The AI's answer wasn't usable twice in a row ({e}). Try again.") from e
    return ground(draft, basics, redacted)


def to_yaml(imported: Imported, source: Path, today: date) -> str:
    header = (
        f"# Imported from {source.name} on {today.isoformat()} by `jobradar profile import`.\n"
        "# Check every line: fix anything wrong, add **bold**, tags and answers. JobRadar only\n"
        "# ever rephrases what is here, never adds to it. See profile.example.yaml for all keys.\n"
    )
    body = yaml.safe_dump(imported.profile, sort_keys=False, allow_unicode=True, width=100)
    return header + "\n" + body


def target_path(out: Path, force: bool) -> Path:
    """`out`, or `<name>.imported.yaml` next to it when it exists and `force` is off."""
    if force or not out.exists():
        return out
    return out.with_name(f"{out.stem}.imported{out.suffix}")
