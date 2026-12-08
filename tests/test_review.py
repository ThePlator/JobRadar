import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from jobradar.db.models import JobStatus
from jobradar.db.repo import Repo
from jobradar.llm import LLM
from jobradar.queue.tasks import Defer
from jobradar.resume import review as panel
from jobradar.resume.review import REVIEWERS, Review, ReviewerAnswer, merge, redact
from tests.conftest import FakeClock
from tests.fakes import FakeCompletion, llm_settings

ROOT = Path(__file__).resolve().parents[1]
PROFILE: dict[str, Any] = yaml.safe_load((ROOT / "profile.example.yaml").read_text())
RESUME = """Your Name
Software Engineer | Backend & Full-Stack
you@example.com | +91-90000-00000 | github.com/yourname | linkedin.com/in/yourname
Experience
Software Engineering Intern, Example Labs
Built a REST API in FastAPI and PostgreSQL for the internal billing team, serving 12 internal tools.
Cut the slowest report query from 9 s to 1.2 s with composite indexes and a rewritten join.
Skills: Python, Java, SQL, Docker
"""
QUOTE = "Cut the slowest report query from 9 s to 1.2 s"


def answer(score: float, *findings: dict[str, str], verdict: str = "Fine.") -> dict[str, Any]:
    return {"score": score, "verdict": verdict, "findings": list(findings)}


def finding(quote: str, severity: str = "major", problem: str = "Vague.",
            fix: str = "Say more.") -> dict[str, str]:  # fmt: skip
    return {"quote": quote, "problem": problem, "fix": fix, "severity": severity}


def five(**by_reviewer: dict[str, Any]) -> list[dict[str, Any]]:
    """The panel's answers in REVIEWERS order; anyone not given scores 7 with no findings."""
    return [by_reviewer.get(r.key, answer(7)) for r in REVIEWERS]


def make_job(repo: Repo, tmp_path: Path, pages_ok: bool = True, ats: dict[str, Any] | None = None,
             required: list[str] | None = None) -> Any:  # fmt: skip
    repo.get_or_create_job("job1", "https://acme.com/jobs/1")
    data = json.dumps({"company": "Acme", "role": "Backend Intern",
                       "skills_required": required or ["Python", "Kubernetes"]})  # fmt: skip
    repo.save_extraction("job1", data, "Acme", "Backend Intern", None, "rules-v1",
                         JobStatus.EXTRACTED)  # fmt: skip
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(b"%PDF")
    record = {"pages": 1, "ats": ats or {"problems": [], "skills_not_on_resume": []}}
    return repo.save_artifact("job1", "resume", 2, str(pdf), json.dumps(record))


# ---- merging -----------------------------------------------------------------------------


def test_only_findings_that_quote_the_resume_are_kept() -> None:
    review = Review("job1", 1, 1, "r.pdf")
    answers = {
        "recruiter": ReviewerAnswer.model_validate(answer(6, finding(QUOTE), finding("Led a team of 40"))),
        "tech_lead": ReviewerAnswer.model_validate(answer(8, finding("  cut the slowest REPORT query from 9 s to 1.2 s ", "blocker", "Too vague."))),
        "ats": ReviewerAnswer.model_validate(answer(7, finding("FastAPI"))),  # too short to place
    }  # fmt: skip
    merge(review, answers, redact(RESUME, PROFILE))
    assert review.dropped == 2  # "Led a team of 40" isn't on it; "FastAPI" is too short
    [only] = review.findings
    assert only.reviewers == ["Recruiter", "Tech lead"]  # one passage, two reviewers
    assert (only.severity, only.problem) == ("blocker", "Too vague.")  # the most serious wins
    # weighted by the reviewers who answered: (0.2*6 + 0.3*8 + 0.2*7) / 0.7
    assert review.score == 7.1
    assert review.scores == {"Recruiter": 6, "Tech lead": 8, "ATS and keywords": 7}


def test_findings_are_ordered_blockers_first() -> None:
    review = Review("job1", 1, 1, "r.pdf")
    resume = redact(RESUME, PROFILE)
    answers = {"impact": ReviewerAnswer.model_validate(answer(
        5,
        finding("Skills: Python, Java, SQL, Docker", "minor"),
        finding(QUOTE, "blocker"),
        finding("Built a REST API in FastAPI and PostgreSQL", "major"),
    ))}  # fmt: skip
    merge(review, answers, resume)
    assert [f.severity for f in review.findings] == ["blocker", "major", "minor"]


def test_contact_details_are_cut_from_what_reviewers_read() -> None:
    text = redact(RESUME, PROFILE)
    for private in ("Your Name", "you@example.com", "90000", "github.com", "linkedin"):
        assert private.casefold() not in text.casefold()
    assert QUOTE in text and "Software Engineer | Backend" in text


# ---- the whole review --------------------------------------------------------------------


async def test_a_review_with_five_reviewers(repo: Repo, clock: FakeClock, tmp_path: Path) -> None:
    artifact = make_job(repo, tmp_path,
                        ats={"problems": ["dates written with a long dash"],
                             "skills_not_on_resume": ["Git"]})  # fmt: skip
    fake = FakeCompletion(*five(tech_lead=answer(8, finding(QUOTE, "major"))))
    llm = LLM(llm_settings(), repo, clock=clock, completion=fake)

    result = await panel.review_resume(repo, artifact, PROFILE, llm, "gemini/x", RESUME, 2)

    assert len(fake.calls) == 5
    for call in fake.calls:
        prompt = call["messages"][0]["content"]
        assert "Your Name" not in prompt and "you@example.com" not in prompt
        assert "90000" not in prompt and "Backend Intern" in prompt
    assert result.blockers == ["the resume is 2 pages; it must fit on one",
                               "hiring software: dates written with a long dash"]  # fmt: skip
    assert result.skills_hidden == ["Git"]
    assert result.skills_missing == ["Kubernetes"]  # the profile has Python, not Kubernetes
    assert [f.quote for f in result.findings] == [QUOTE]
    saved = repo.latest_review("job1")
    assert saved is not None and json.loads(saved.result_json)["score"] == result.score

    again = await panel.review_resume(repo, artifact, PROFILE, llm, "gemini/x", RESUME, 1)
    assert len(fake.calls) == 5  # the same resume again: every answer from the cache
    assert again.score == result.score


async def test_a_reviewer_that_fails_is_noted_not_fatal(
    repo: Repo, clock: FakeClock, tmp_path: Path
) -> None:
    artifact = make_job(repo, tmp_path)
    answers: list[Any] = five()
    answers[0:0] = ["not json"]  # the recruiter answers badly twice
    answers[1:1] = ["still not json"]
    llm = LLM(llm_settings(), repo, clock=clock, completion=FakeCompletion(*answers))
    result = await panel.review_resume(repo, artifact, PROFILE, llm, "gemini/x", RESUME, 1)
    assert "Recruiter" not in result.scores and len(result.scores) == 4
    assert result.notes and result.notes[0].startswith("Recruiter didn't answer")


async def test_without_a_key_only_the_code_checks_run(repo: Repo, tmp_path: Path) -> None:
    artifact = make_job(repo, tmp_path)
    result = await panel.review_resume(repo, artifact, PROFILE, None, "gemini/x", RESUME, 1)
    assert result.score is None and result.findings == [] and result.skills_missing


async def test_a_used_up_budget_says_so(repo: Repo, clock: FakeClock, tmp_path: Path) -> None:
    artifact = make_job(repo, tmp_path)
    repo.llm_cache_put("spent", "{}", 1000.0)  # far over today's budget
    llm = LLM(llm_settings(), repo, clock=clock, completion=FakeCompletion())
    with pytest.raises(Defer):
        await panel.review_resume(repo, artifact, PROFILE, llm, "gemini/x", RESUME, 1)


# ---- picking the job ---------------------------------------------------------------------


def test_jobs_at_company_matches_text_not_wildcards(repo: Repo) -> None:
    for jid, company in (("a1", "Stripe"), ("a2", "Stripe India"), ("a3", "100% Labs")):
        repo.get_or_create_job(jid, f"https://x.com/{jid}")
        repo.save_extraction(jid, "{}", company, "SDE", None, "rules-v1", JobStatus.EXTRACTED)
    assert {j[0] for j in repo.jobs_at_company("stripe")} == {"a1", "a2"}
    assert [j[0] for j in repo.jobs_at_company("100%")] == ["a3"]
    assert repo.jobs_at_company("%") == []  # too short to search for


def test_pick_job_by_company_asks_which(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    from jobradar import __main__ as cli

    for jid, role in (("b1", "Backend Intern"), ("b2", "Data Intern")):
        repo.get_or_create_job(jid, f"https://x.com/{jid}")
        repo.save_extraction(jid, "{}", "Acme", role, None, "rules-v1", JobStatus.EXTRACTED)
    repo.save_artifact("b1", "resume", 3, "r.pdf", "{}")
    shown: list[str] = []
    monkeypatch.setattr(cli.typer, "echo", lambda line="", **k: shown.append(str(line)))
    monkeypatch.setattr(cli.typer, "prompt", lambda *a, **k: 1)
    assert cli._pick_job(repo, "acme") == "b1"  # the one with a resume is listed first
    assert shown[0].endswith("(b1, resume v3)") and shown[1].endswith("(b2, no resume yet)")
