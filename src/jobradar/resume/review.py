"""`jobradar resume review <job>`: a panel's review of one job's resume, on demand only.

1. Code checks, free: still one page, what hiring software reads (ats.check), the job's skills
   the resume doesn't show, and the ones your profile doesn't have.
2. Five reviewers, one `writer_model` call each, in parallel (each answer is cached by its
   prompt, so asking again about the same resume costs nothing).
3. Merged in code: a weighted score; blockers from the code checks and from findings marked
   blocking. A finding must quote the resume exactly, or it's dropped: a reviewer can't
   comment on something the resume doesn't say.

Contact details never reach a prompt: they're cut from the resume text first.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from jobradar.db.models import Artifact
from jobradar.db.repo import Repo
from jobradar.llm import LLM, SchemaError, load_prompt
from jobradar.pipeline.schemas import JobPosting
from jobradar.providers.skills_rule import compare_skills
from jobradar.queue.tasks import Defer, RetryableError

PAGE_TEXT_LIMIT = 4000
MIN_QUOTE_CHARS = 12
SEVERITIES = ("blocker", "major", "minor")


@dataclass(frozen=True)
class Reviewer:
    key: str
    name: str
    weight: float
    lens: str


REVIEWERS = (
    Reviewer("recruiter", "Recruiter", 0.20,
             "A campus recruiter screening many resumes for this role. Would you pass this one on "
             "after a 10-second scan? Judge the top third, clarity, and whether the role fits."),
    Reviewer("tech_lead", "Tech lead", 0.30,
             "The engineer who would lead this hire. Does the work shown prove the skills this "
             "job needs, at the right depth? Are the technical claims specific and believable?"),
    Reviewer("ats", "ATS and keywords", 0.20,
             "A hiring system plus the recruiter's keyword search. Which of the job's own words "
             "does the resume use where it really shows them, and which are missing or hidden?"),
    Reviewer("skeptic", "Devil's advocate", 0.15,
             "The reviewer looking for reasons to say no: gaps, vague claims, anything that reads "
             "as padding or doesn't fit this job."),
    Reviewer("impact", "Impact editor", 0.15,
             "An editor of bullet points: weak verbs, bullets with no result, results without the "
             "thing they measure, and wording that could be shorter."),
)  # fmt: skip


class ReviewerFinding(BaseModel):
    quote: str
    problem: str
    fix: str
    severity: Literal["blocker", "major", "minor"] = "minor"


class ReviewerAnswer(BaseModel):
    score: float = Field(ge=0, le=10)
    verdict: str = ""
    findings: list[ReviewerFinding] = Field(default_factory=list, max_length=8)


@dataclass
class Finding:
    severity: str
    quote: str
    problem: str
    fix: str
    reviewers: list[str] = field(default_factory=list)


@dataclass
class Review:
    job_id: str
    artifact_id: int | None
    version: int
    pdf: str
    score: float | None = None  # None: no reviewer answered
    scores: dict[str, float] = field(default_factory=dict)  # reviewer name -> score
    verdicts: dict[str, str] = field(default_factory=dict)
    blockers: list[str] = field(default_factory=list)  # from the code checks
    findings: list[Finding] = field(default_factory=list)
    skills_hidden: list[str] = field(default_factory=list)  # you have them; not on the page
    skills_missing: list[str] = field(default_factory=list)  # the job asks; your profile lacks
    dropped: int = 0  # findings that didn't quote the resume
    notes: list[str] = field(default_factory=list)  # why some reviewers didn't answer

    def to_json(self) -> str:
        return json.dumps(asdict(self))


# ---- inputs -----------------------------------------------------------------------------


def _flat(text: str) -> str:
    return " ".join(text.replace("**", "").split()).casefold()


def private_values(profile: dict[str, Any]) -> list[str]:
    """Name (and its parts), email, phone and links from profile.yaml."""
    basics: dict[str, Any] = b if isinstance(b := profile.get("basics"), dict) else {}
    values = [str(basics.get(k) or "") for k in ("name", "email", "phone")]
    links: dict[str, Any] = x if isinstance(x := basics.get("links"), dict) else {}
    values += [str(v) for v in links.values()]
    name = str(basics.get("name") or "")
    values += [part for part in name.split() if len(part) > 2]
    return sorted({v.strip() for v in values if v.strip()}, key=len, reverse=True)


def redact(text: str, profile: dict[str, Any]) -> str:
    """The resume's text without contact details, for the reviewers."""
    text = re.sub(r"(?:https?://|www\.)\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+", " ", text)
    for value in private_values(profile):
        text = re.sub(re.escape(value), " ", text, flags=re.IGNORECASE)
        bare = re.sub(r"^https?://(www\.)?", "", value)
        if bare != value:
            text = re.sub(re.escape(bare), " ", text, flags=re.IGNORECASE)
    basics = b if isinstance(b := profile.get("basics"), dict) else {}
    phone_digits = re.sub(r"\D", "", str(basics.get("phone") or ""))
    if len(phone_digits) >= 7:
        text = re.sub(r"\+?[\d\s()-]{7,}", lambda m: " " if phone_digits[-7:] in
                      re.sub(r"\D", "", m.group()) else m.group(), text)  # fmt: skip
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def job_text(posting: JobPosting, page_text: str) -> str:
    lines = [
        f"Role: {posting.role or 'unknown'}",
        f"Company: {posting.company or 'unknown'}",
        f"Must have: {', '.join(posting.skills_required) or 'not stated'}",
        f"Nice to have: {', '.join(posting.skills_preferred) or 'not stated'}",
    ]
    if page_text:
        lines += ["", page_text[:PAGE_TEXT_LIMIT]]
    return "\n".join(lines)


# ---- the review -------------------------------------------------------------------------


def code_checks(review: Review, record: dict[str, Any], posting: JobPosting,
                profile: dict[str, Any], pages: int) -> None:  # fmt: skip
    """Blockers and skill notes that need no AI."""
    if pages > 1:
        review.blockers.append(f"the resume is {pages} pages; it must fit on one")
    ats = record.get("ats") or {}
    review.blockers += [f"hiring software: {p}" for p in ats.get("problems") or []]
    review.skills_hidden = list(ats.get("skills_not_on_resume") or [])
    _, missing = compare_skills(posting.skills_required, profile)
    review.skills_missing = missing


def merge(review: Review, answers: dict[str, ReviewerAnswer], resume_text: str) -> None:
    """The panel's answers into one review: weighted score, quoted findings only."""
    flat = _flat(resume_text)
    total = weight = 0.0
    merged: dict[str, Finding] = {}
    for reviewer in REVIEWERS:
        answer = answers.get(reviewer.key)
        if answer is None:
            continue
        review.scores[reviewer.name] = answer.score
        review.verdicts[reviewer.name] = answer.verdict.strip()
        total += reviewer.weight * answer.score
        weight += reviewer.weight
        for f in answer.findings:
            quote = " ".join(f.quote.replace("**", "").split())
            if len(quote) < MIN_QUOTE_CHARS or _flat(quote) not in flat:
                review.dropped += 1
                continue
            key = _flat(quote)
            if key in merged:  # several reviewers, one passage: keep the most serious
                found = merged[key]
                found.reviewers.append(reviewer.name)
                if SEVERITIES.index(f.severity) < SEVERITIES.index(found.severity):
                    found.severity, found.problem, found.fix = f.severity, f.problem, f.fix
            else:
                merged[key] = Finding(f.severity, quote, f.problem.strip(), f.fix.strip(),
                                      [reviewer.name])  # fmt: skip
    if weight:
        review.score = round(total / weight, 1)
    review.findings = sorted(
        merged.values(), key=lambda f: (SEVERITIES.index(f.severity), -len(f.reviewers))
    )


async def run_panel(
    llm: LLM, model: str, job: str, resume: str
) -> tuple[dict[str, ReviewerAnswer], list[str]]:
    """Every reviewer's answer, and why any are missing. Raises Defer when the day's AI
    budget is used up."""
    prompt = load_prompt("review")

    async def ask(reviewer: Reviewer) -> ReviewerAnswer:
        return await llm.structured(model, prompt, ReviewerAnswer, lens=reviewer.lens, job=job,
                                    resume=resume)  # fmt: skip

    results = await asyncio.gather(*(ask(r) for r in REVIEWERS), return_exceptions=True)
    answers: dict[str, ReviewerAnswer] = {}
    notes: list[str] = []
    for reviewer, result in zip(REVIEWERS, results, strict=True):
        if isinstance(result, ReviewerAnswer):
            answers[reviewer.key] = result
        elif isinstance(result, Defer):
            raise result
        elif isinstance(result, SchemaError | RetryableError):
            notes.append(f"{reviewer.name} didn't answer: {str(result).splitlines()[0][:120]}")
        elif isinstance(result, BaseException):
            raise result
    return answers, notes


async def review_resume(
    repo: Repo, artifact: Artifact, profile: dict[str, Any], llm: LLM | None, model: str,
    resume_text: str, pages: int,
) -> Review:  # fmt: skip
    """The review of this resume version. With no LLM, only the code checks run."""
    job = repo.get_job(artifact.job_id)
    posting = (JobPosting.model_validate_json(job.data_json)
               if job is not None and job.data_json else JobPosting())  # fmt: skip
    record = json.loads(artifact.content_json or "{}")
    review = Review(artifact.job_id, artifact.id, artifact.version, artifact.local_path or "")
    code_checks(review, record, posting, profile, pages)
    if llm is not None:
        page = repo.get_page(artifact.job_id)
        text = redact(resume_text, profile)
        answers, review.notes = await run_panel(
            llm, model, job_text(posting, (page.text or "") if page else ""), text
        )
        merge(review, answers, text)
    repo.save_review(artifact.job_id, artifact.id, review.to_json())
    return review


def pdf_pages(pdf: Path) -> int:
    from jobradar.resume.validate import page_count

    return page_count(pdf)


# ---- applying the fixes (`--apply`) ------------------------------------------------------

MAX_ROUNDS = 2


def blocking(review: Review) -> bool:
    return bool(review.blockers) or any(f.severity == "blocker" for f in review.findings)


def fix_list(review: Review) -> list[str]:
    """What the next tailoring is asked to change: each finding, and the job's skills you
    have that the resume hides. Skills your profile lacks are never on it: no fact is added."""
    fixes = [f'"{f.quote}": {f.problem} Fix: {f.fix}' for f in review.findings]
    if review.skills_hidden:
        fixes.append("Show these skills, which the candidate has, where a bullet or the skills "
                     "list really supports them: " + ", ".join(review.skills_hidden))  # fmt: skip
    return fixes


def changed_lines(before: str, after: str, limit: int = 6) -> list[tuple[str, str]]:
    """(old line, new line) pairs that differ, for a short "what changed" list."""
    import difflib

    old = [" ".join(line.split()) for line in before.splitlines() if line.strip()]
    new = [" ".join(line.split()) for line in after.splitlines() if line.strip()]
    pairs: list[tuple[str, str]] = []
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op == "equal":
            continue
        gone, came = old[a1:a2], new[b1:b2]
        for i in range(max(len(gone), len(came))):
            pairs.append((gone[i] if i < len(gone) else "", came[i] if i < len(came) else ""))
    return pairs[:limit]


@dataclass
class Round:
    review: Review
    fixed: list[str] = field(default_factory=list)  # tailored text put back to your own words
    changed: list[tuple[str, str]] = field(default_factory=list)


async def apply_review(
    builder: Any, repo: Repo, job_id: str, profile: dict[str, Any], llm: LLM, model: str,
    first: Review, first_text: str,
) -> list[Round]:  # fmt: skip
    """Rebuild the resume with the review's fixes and review it again, at most MAX_ROUNDS
    times; stop as soon as nothing is blocking. Every round is a new resume version (the old
    ones stay), and the builder's grounding check (code, never an AI) runs on each."""
    from jobradar.resume.ats import pdf_text

    rounds: list[Round] = []
    current, text = first, first_text
    for _ in range(MAX_ROUNDS):
        fixes = fix_list(current)
        if not fixes:
            break
        artifact = await builder.build_job(job_id, tailored=True, fixes=fixes)
        pdf = Path(artifact.local_path or "")
        new_text = pdf_text(pdf)
        current = await review_resume(repo, artifact, profile, llm, model, new_text,
                                      pdf_pages(pdf))  # fmt: skip
        record = json.loads(artifact.content_json or "{}")
        rounds.append(Round(current, list(record.get("fixed") or []),
                            changed_lines(text, new_text)))  # fmt: skip
        text = new_text
        if not blocking(current):
            break
    return rounds


# ---- the dashboard's button: a queued task ----------------------------------------------


def usable_pdf(artifact: Artifact | None) -> Path | None:
    if artifact is None or not artifact.local_path:
        return None
    pdf = Path(artifact.local_path)
    return pdf if pdf.is_file() else None


class ReviewTask:
    """Runs REVIEW_RESUME for the dashboard: reviews the job's latest resume (building one
    first if there's none) and, with `apply`, fixes and reviews again. Results are saved by
    review_resume, where the job page reads them."""

    def __init__(self, repo: Repo, builder: Any, llm: LLM, model: str, profile_path: Path) -> None:
        self.repo, self.builder, self.llm, self.model = repo, builder, llm, model
        self.profile_path = profile_path

    async def run(self, task: Any) -> None:
        from jobradar.config import ConfigError
        from jobradar.profile import load_profile
        from jobradar.queue.tasks import PermanentError
        from jobradar.resume.ats import pdf_text

        job_id = str(task.key)
        try:
            profile = load_profile(self.profile_path)
        except ConfigError as e:
            raise PermanentError(str(e)) from e
        artifact = self.repo.latest_artifact(job_id)
        pdf = usable_pdf(artifact)
        if artifact is None or pdf is None:
            artifact = await self.builder.build_job(job_id)
            pdf = usable_pdf(artifact)
            if pdf is None:
                raise PermanentError("the resume was built but its PDF isn't there")
        text = pdf_text(pdf)
        first = await review_resume(self.repo, artifact, profile, self.llm, self.model, text,
                                    pdf_pages(pdf))  # fmt: skip
        if task.payload.get("apply"):
            await apply_review(self.builder, self.repo, job_id, profile, self.llm, self.model,
                               first, text)  # fmt: skip
