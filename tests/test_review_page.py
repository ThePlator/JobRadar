import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jobradar.config import AppConfig, Secrets, Settings
from jobradar.db.repo import Repo
from jobradar.llm import LLM
from jobradar.pipeline.task_types import REVIEW_RESUME
from jobradar.queue.tasks import TaskQueue
from jobradar.resume.review import ReviewTask
from jobradar.web.app import create_app
from tests.conftest import FakeClock
from tests.fakes import FakeCompletion, llm_settings
from tests.test_digest import EXAMPLE_PROFILE
from tests.test_review import BULLETS, QUOTE, FakeBuilder, answer, finding, five
from tests.test_web import add

FORM = {"content-type": "application/x-www-form-urlencoded"}
JOB = "job1"


def app(repo: Repo, clock: FakeClock, key: bool = True) -> TestClient:
    s = Settings(
        config=AppConfig.model_validate({
            "sources": {"telegram": {"enabled": False}}, "notion": {"enabled": False},
            "matching": {"profile_path": str(EXAMPLE_PROFILE)},
        }),
        secrets=Secrets.model_validate({"gemini_api_key": "k"} if key else {}),
    )  # fmt: skip
    return TestClient(create_app(s, repo, clock), base_url="http://127.0.0.1:8080")


def token(repo: Repo) -> str:
    return repo.get_setting("web_token") or ""


def saved_review(repo: Repo, artifact_id: int | None, **extra: Any) -> None:
    review = {
        "job_id": JOB, "artifact_id": artifact_id, "version": 1, "pdf": "r.pdf", "score": 6.4,
        "scores": {"Recruiter": 6, "Tech lead": 7}, "verdicts": {"Recruiter": "Close."},
        "blockers": ["the resume is 2 pages; it must fit on one"],
        "findings": [{"severity": "blocker", "quote": "Built <b>things</b> & more",
                      "problem": "Vague.", "fix": "Say what.", "reviewers": ["Tech lead"]}],
        "skills_hidden": ["Git"], "skills_missing": ["Kubernetes"], "dropped": 2, "notes": [],
        **extra,
    }  # fmt: skip
    repo.save_review(JOB, artifact_id, json.dumps(review))


def test_the_job_page_shows_the_review(repo: Repo, clock: FakeClock) -> None:
    add(repo, JOB)
    artifact = repo.save_artifact(JOB, "resume", 1, "r.pdf", "{}")
    saved_review(repo, artifact.id)
    page = app(repo, clock).get(f"/jobs/{JOB}").text
    assert "<b>6.4</b><span>/10</span>" in page and "2 to fix before you apply" in page
    assert "<blockquote>Built &lt;b&gt;things&lt;/b&gt; &amp; more</blockquote>" in page  # text
    assert "the resume is 2 pages" in page and "Kubernetes" in page and "Git" in page
    assert ">Apply fixes</button>" in page and ">Review again</button>" in page
    assert "2 comments left out: they didn't quote the resume." in page

    repo.save_artifact(JOB, "resume", 2, "r2.pdf", "{}")  # a newer version since
    page = app(repo, clock).get(f"/jobs/{JOB}").text
    assert "This review read version 1; there's a newer version." in page
    assert ">Apply fixes</button>" not in page  # fixes were for the old version


def test_without_a_key_the_page_says_how_to_add_one(repo: Repo, clock: FakeClock) -> None:
    add(repo, JOB)
    page = app(repo, clock, key=False).get(f"/jobs/{JOB}").text
    assert "The reviewers need an AI key" in page and ">Review this resume</button>" not in page


def test_reviews_are_queued_only_when_asked(repo: Repo, clock: FakeClock) -> None:
    add(repo, JOB)
    client = app(repo, clock)
    assert ">Review this resume</button>" in client.get(f"/jobs/{JOB}").text
    assert not repo.task_waiting(REVIEW_RESUME, JOB)  # nothing runs by itself
    assert client.post(f"/jobs/{JOB}/review", content="apply=0", headers=FORM).status_code == 403
    sent = FORM | {"x-jobradar-token": token(repo)}
    out = client.post(f"/jobs/{JOB}/review", content="apply=1", headers=sent)
    assert out.status_code == 200 and out.json()["ok"] and out.json()["review"] is None
    task = TaskQueue(repo).claim([REVIEW_RESUME])
    assert task is not None and task.key == JOB and task.payload == {"apply": True}
    state = client.get(f"/api/jobs/{JOB}/review").json()
    assert state == {"review": None, "running": True}
    again = client.post(f"/jobs/{JOB}/review", content="apply=0", headers=sent)
    assert again.status_code == 409 and "already running" in again.json()["message"]
    assert client.post("/jobs/nope/review", content="apply=0", headers=sent).status_code == 404


def test_no_key_refuses_to_queue(repo: Repo, clock: FakeClock) -> None:
    add(repo, JOB)
    client = app(repo, clock, key=False)
    out = client.post(f"/jobs/{JOB}/review", content="apply=0",
                      headers=FORM | {"x-jobradar-token": token(repo)})  # fmt: skip
    assert out.status_code == 409 and "GEMINI_API_KEY" in out.json()["message"]
    assert not repo.task_waiting(REVIEW_RESUME, JOB)


# ---- the worker's task -------------------------------------------------------------------


class Task:
    def __init__(self, apply: bool) -> None:
        self.key, self.payload = JOB, {"apply": apply}


async def test_the_task_builds_a_resume_first_when_there_is_none(
    repo: Repo, clock: FakeClock, tmp_path: Path
) -> None:
    add(repo, JOB)
    fake = FakeCompletion(*five(tech_lead=answer(8, finding(BULLETS[1][:40], "major"))))
    llm = LLM(llm_settings(), repo, clock=clock, completion=fake)
    builder = FakeBuilder(repo, tmp_path, [BULLETS])
    await ReviewTask(repo, builder, llm, "m", EXAMPLE_PROFILE).run(Task(apply=False))
    assert builder.fixes == [[]]  # built once, with no fixes
    saved = repo.latest_review(JOB)
    assert saved is not None and json.loads(saved.result_json)["version"] == 1


async def test_the_task_applies_fixes_when_asked(
    repo: Repo, clock: FakeClock, tmp_path: Path
) -> None:
    add(repo, JOB)
    blocking = five(tech_lead=answer(5, finding(BULLETS[1][:40], "blocker")))
    fake = FakeCompletion(*blocking, *five())  # the first review blocks; the next is clear
    llm = LLM(llm_settings(), repo, clock=clock, completion=fake)
    builder = FakeBuilder(repo, tmp_path, [BULLETS, [*BULLETS, "Wrote the runbook."]])  # v2 differs
    await ReviewTask(repo, builder, llm, "m", EXAMPLE_PROFILE).run(Task(apply=True))
    assert len(builder.fixes) == 2 and QUOTE not in builder.fixes[1][0]
    assert BULLETS[1][:40] in builder.fixes[1][0]
    saved = repo.latest_review(JOB)
    assert saved is not None and json.loads(saved.result_json)["version"] == 2


def test_the_worker_runs_reviews_only_with_a_key(repo: Repo, queue: TaskQueue) -> None:
    from jobradar.app import Pipeline

    base = {"sources": {"telegram": {"enabled": False}}, "notion": {"enabled": False}}
    with_key = Settings(config=AppConfig.model_validate(base),
                        secrets=Secrets.model_validate({"gemini_api_key": "k"}))  # fmt: skip
    without = Settings(config=AppConfig.model_validate(base), secrets=Secrets())
    assert REVIEW_RESUME in Pipeline(with_key, repo, queue, None).worker.handlers
    assert REVIEW_RESUME not in Pipeline(without, repo, queue, None).worker.handlers
