from datetime import timedelta
from typing import Any

import respx

from jobradar.db.repo import Repo
from jobradar.pipeline.dedupe import job_id_for_url
from jobradar.pipeline.ingest import Ingest, make_emit
from jobradar.queue.tasks import TaskQueue
from jobradar.sources.boards import first_read
from tests.conftest import FakeClock
from tests.test_boards import GH, STRIPE, Inbox, watcher
from tests.test_ingest import drain, msg


def gh(
    job_id: int, title: str, published: str, location: str = "Bengaluru, India"
) -> dict[str, Any]:
    return {"id": job_id, "title": title, "location": {"name": location},
            "absolute_url": f"https://job-boards.greenhouse.io/stripe/jobs/{job_id}",
            "first_published": published}  # fmt: skip


@respx.mock
async def test_a_first_read_shows_the_newest_recent_postings_quietly(
    repo: Repo, queue: TaskQueue, clock: FakeClock
) -> None:
    inbox = Inbox()
    w = watcher(repo, queue, clock, inbox)  # the clock is 2026-10-08 09:00 UTC
    jobs = [gh(n, "Software Engineer", f"2026-10-0{1 + n % 7}T06:00:00Z") for n in range(40)]
    jobs += [
        gh(100, "Software Engineer", "2026-09-20T06:00:00Z"),  # over a week old
        gh(101, "Senior Staff Engineer", "2026-10-07T06:00:00Z"),  # too senior
        gh(102, "Software Engineer", "2026-10-07T06:00:00Z", "Dublin, Ireland"),  # not India
        {**gh(103, "Software Engineer", ""), "first_published": None},  # no date
    ]
    respx.get(GH).respond(json={"jobs": jobs})
    await w.check_board(STRIPE)

    got = inbox.got
    assert len(got) == first_read.PER_BOARD == 30
    assert all(m.quiet for m in got)
    dates = [m.posted_at for m in got]
    assert dates == sorted(dates, reverse=True)  # newest first
    assert not {"100", "101", "102", "103"} & {m.message_id for m in got}
    assert repo.get_board(STRIPE.key).new_total == 0  # "passed on" counts new postings only


def test_the_daily_cap_covers_every_first_read(repo: Repo, clock: FakeClock) -> None:
    now = clock()
    takes = [first_read.allowance(repo, now, 30) for _ in range(11)]
    assert takes == [30] * 10 + [0]  # 300 a day
    assert first_read.allowance(repo, now, 5) == 0
    assert first_read.allowance(repo, now + timedelta(days=1), 50) == 30  # a new day


async def test_jobs_from_a_first_read_are_never_emailed(repo: Repo, queue: TaskQueue) -> None:
    emit = make_emit(repo, queue)
    ingest = Ingest(repo, queue)
    await emit(msg("-1001", "1", "SDE https://acme.com/j/1").model_copy(update={"quiet": True}))
    await emit(msg("-1001", "2", "SDE https://acme.com/j/2"))
    await drain(ingest, queue)
    quiet, loud = job_id_for_url("https://acme.com/j/1"), job_id_for_url("https://acme.com/j/2")
    assert not repo.queue_alert(quiet)  # its one alert is used up, unsent
    assert repo.pending_alerts() == []
    assert repo.queue_alert(loud)  # an ordinary post can still alert
    assert repo.pending_alerts() == [loud]


async def test_a_quiet_post_of_a_job_already_known_changes_nothing(
    repo: Repo, queue: TaskQueue
) -> None:
    emit = make_emit(repo, queue)
    ingest = Ingest(repo, queue)
    await emit(msg("-1001", "1", "SDE https://acme.com/j/1"))
    await drain(ingest, queue)
    await emit(msg("-1002", "5", "SDE https://acme.com/j/1").model_copy(update={"quiet": True}))
    await drain(ingest, queue)
    assert repo.queue_alert(job_id_for_url("https://acme.com/j/1"))  # still free to alert
