"""SQLModel tables: source, raw_message, job, job_source, artifact, task, llm_cache; and for the
SaaS, users, plans and user_jobs.

Mirrors the LLD schema. Timestamps are UTC text from `jobradar.clock.to_iso`.
"""

from collections.abc import Iterable
from enum import StrEnum

from sqlalchemy import CheckConstraint, Index, UniqueConstraint, text
from sqlmodel import Field, SQLModel

from jobradar.db.types import IsoTime, JsonText


class Platform(StrEnum):
    TELEGRAM = "telegram"
    EMAIL = "email"
    WHATSAPP = "whatsapp"
    MANUAL = "manual"  # `jobradar add <url>`
    BOARD = "board"  # a company's job board (Greenhouse, Lever, Ashby, SmartRecruiters)
    PAGE = "page"  # a watched web page, e.g. a hiring-drive page (sources.pages)


class JobStatus(StrEnum):
    DISCOVERED = "discovered"
    EXTRACTED = "extracted"
    NEEDS_REVIEW = "needs_review"
    DISCARDED = "discarded"
    NEW = "new"
    HIDDEN = "hidden"
    SHORTLISTED = "shortlisted"
    RESUME_READY = "resume_ready"
    APPLIED = "applied"
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    SKIPPED = "skipped"


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


def _in(column: str, values: Iterable[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


class SourceApproval(StrEnum):
    """Whether the platform reads this source. A suggestion stays pending until an admin says."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class SourceOrigin(StrEnum):
    """Where the row came from. Only `config`, and an approved `suggestion`, are a watch list.
    `seen` is a chat or board a message already arrived from: kept for history, not re-read."""

    CONFIG = "config"
    SUGGESTION = "suggestion"
    SEEN = "seen"


# The sources people follow: approved and on the watch list (`s` is `source`). Seen ones are
# only history, so nobody follows them.
WATCHED_SQL = "s.approval = 'approved' AND s.origin IN ('config', 'suggestion')"


def is_watched(approval: str, origin: str) -> bool:
    """An approved source on the watch list (see WATCHED_SQL)."""
    return approval == SourceApproval.APPROVED.value and origin != SourceOrigin.SEEN.value


class Source(SQLModel, table=True):
    __tablename__ = "source"
    __table_args__ = (
        UniqueConstraint("platform", "chat_id"),
        CheckConstraint(_in("platform", Platform), name="source_platform"),
        CheckConstraint(_in("approval", SourceApproval), name="source_approval"),
        CheckConstraint(_in("origin", SourceOrigin), name="source_origin"),
    )

    id: int | None = Field(default=None, primary_key=True)
    platform: str
    chat_id: str  # the catalog key: peer id, "greenhouse:stripe", "page:https://…"
    title: str | None = None
    enabled: bool = True
    last_msg_id: int | None = None  # catch-up point
    approval: str = SourceApproval.APPROVED.value  # pending until an admin approves a suggestion
    origin: str = SourceOrigin.SEEN.value  # config and suggestion are watched; seen is history
    suggested_by: str | None = Field(default=None, foreign_key="users.id")
    detail_json: str | None = Field(default=None, sa_type=JsonText)  # how to read a suggestion
    last_ok_at: str | None = Field(default=None, sa_type=IsoTime)  # last read that worked


class RawMessage(SQLModel, table=True):
    __tablename__ = "raw_message"
    __table_args__ = (UniqueConstraint("source_id", "message_id"),)

    id: int | None = Field(default=None, primary_key=True)
    source_id: int = Field(foreign_key="source.id")
    message_id: str
    text: str | None = None
    urls_json: str = Field(default="[]", sa_type=JsonText)
    media_path: str | None = None  # saved image for OCR
    posted_at: str = Field(sa_type=IsoTime)
    received_at: str = Field(sa_type=IsoTime)
    processed: bool = False


# Where the pipeline is with a posting: true for everyone (the catalog).
CATALOG_STATUSES = (JobStatus.DISCOVERED, JobStatus.EXTRACTED, JobStatus.NEEDS_REVIEW,
                    JobStatus.DISCARDED)  # fmt: skip
# What one person's view of a job is: matched (new or hidden), or where they moved it.
USER_STATUSES = tuple(s for s in JobStatus if s not in CATALOG_STATUSES)
OWNER = "owner"  # the self-hosted app's one user; the SaaS owner signs in as this user


class JobRow(SQLModel, table=True):
    """A job posting as everyone sees it (SAASPLAN.md section 8: the catalog). One person's
    score, status and Notion page are in `user_jobs`; `Job` joins the two."""

    __tablename__ = "job"
    __table_args__ = (
        CheckConstraint("scam_risk IN ('low', 'medium', 'high')", name="job_scam_risk"),
        CheckConstraint(_in("status", CATALOG_STATUSES), name="job_status_value"),
        Index("job_fingerprint", "fingerprint"),
        Index("job_status", "status"),
    )

    id: str = Field(primary_key=True)  # sha1(canonical_url) or sha1(fingerprint)
    canonical_url: str | None = Field(default=None, unique=True)
    fingerprint: str | None = None  # norm(company)|norm(role)|norm(location)
    company: str | None = None
    role: str | None = None
    deadline: str | None = None
    data_json: str | None = Field(default=None, sa_type=JsonText)  # full JobPosting
    scam_risk: str | None = None
    status: str = JobStatus.DISCOVERED.value  # one of CATALOG_STATUSES
    status_reason: str | None = None  # why it needs a look, e.g. "several jobs in one post"
    prompt_version: str | None = None
    created_at: str = Field(sa_type=IsoTime)
    updated_at: str = Field(sa_type=IsoTime)


class UserJob(SQLModel, table=True):
    """One person's view of one job: its score for them, their status, their Notion page."""

    __tablename__ = "user_jobs"
    __table_args__ = (
        CheckConstraint(_in("status", USER_STATUSES), name="user_jobs_status"),
        Index("user_jobs_status", "user_id", "status"),
        Index("user_jobs_score", "user_id", "score"),
    )

    user_id: str = Field(foreign_key="users.id", primary_key=True)
    job_id: str = Field(foreign_key="job.id", primary_key=True)
    score: int | None = None
    score_reason: str | None = None
    status: str | None = None  # None: not matched yet, the job's own status shows
    user_status_at: str | None = Field(
        default=None, sa_type=IsoTime
    )  # you set the Status: JobRadar never overrides it
    notion_page_id: str | None = None
    notion_synced_at: str | None = Field(default=None, sa_type=IsoTime)
    created_at: str = Field(sa_type=IsoTime)
    updated_at: str = Field(sa_type=IsoTime)


class UserSource(SQLModel, table=True):
    """A catalog source a user follows (SAASPLAN.md PR 8)."""

    __tablename__ = "user_sources"
    __table_args__ = (Index("user_sources_by_source", "source_id", "user_id"),)

    user_id: str = Field(foreign_key="users.id", primary_key=True, ondelete="CASCADE")
    source_id: int = Field(foreign_key="source.id", primary_key=True, ondelete="CASCADE")
    followed_at: str = Field(sa_type=IsoTime)


class Job(SQLModel):
    """A job as one person sees it: the posting (`job`) with their score and status
    (`user_jobs`). What the rest of JobRadar reads; the repo builds it with one join."""

    id: str
    canonical_url: str | None = None
    fingerprint: str | None = None
    company: str | None = None
    role: str | None = None
    deadline: str | None = None
    data_json: str | None = None
    score: int | None = None
    score_reason: str | None = None
    scam_risk: str | None = None
    status: str = JobStatus.DISCOVERED.value
    notion_page_id: str | None = None
    notion_synced_at: str | None = None
    prompt_version: str | None = None
    user_status_at: str | None = None
    created_at: str
    updated_at: str


class JobSource(SQLModel, table=True):
    __tablename__ = "job_source"

    job_id: str = Field(foreign_key="job.id", primary_key=True)
    raw_message_id: int = Field(foreign_key="raw_message.id", primary_key=True)


class Artifact(SQLModel, table=True):
    __tablename__ = "artifact"
    __table_args__ = (
        CheckConstraint("kind IN ('resume', 'kit')", name="artifact_kind"),
        Index("artifact_user_job", "user_id", "job_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    user_id: str = Field(foreign_key="users.id", default=OWNER)  # whose resume
    job_id: str = Field(foreign_key="job.id", index=True)
    kind: str
    version: int = 1
    local_path: str | None = None
    drive_url: str | None = None  # Drive webViewLink, shown in Notion
    content_json: str | None = Field(default=None, sa_type=JsonText)  # tailored content / answers
    created_at: str = Field(sa_type=IsoTime)


class Task(SQLModel, table=True):
    __tablename__ = "task"
    __table_args__ = (
        CheckConstraint(_in("status", TaskStatus), name="task_status_value"),
        Index("task_ready", "status", "run_after"),
        Index(
            "task_catalog_unique",
            "type",
            "key",
            unique=True,
            postgresql_where=text("user_id IS NULL"),
            sqlite_where=text("user_id IS NULL"),
        ),
        Index(
            "task_user_unique",
            "type",
            "key",
            "user_id",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
            sqlite_where=text("user_id IS NOT NULL"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    type: str
    key: str  # idempotency key, e.g. job id
    user_id: str | None = Field(default=None, foreign_key="users.id", ondelete="CASCADE")
    payload: str = Field(default="{}", sa_type=JsonText)
    status: str = TaskStatus.PENDING.value
    attempts: int = 0
    run_after: str = Field(sa_type=IsoTime)
    started_at: str | None = Field(
        default=None, sa_type=IsoTime
    )  # set on claim; finds tasks stuck after a crash
    rerun: bool = False  # re-enqueued while running: run again after this attempt
    priority: int | None = None  # higher runs first (FRESH: work for a job that just arrived)
    last_error: str | None = None


class FetchedPage(SQLModel, table=True):
    """Main text of a job's page (and its JobPosting data, if any), kept between the fetch
    and extract tasks."""

    __tablename__ = "fetched_page"

    job_id: str = Field(foreign_key="job.id", primary_key=True)
    final_url: str | None = None
    title: str | None = None
    text: str | None = None  # None: login wall, blocked, or not HTML; use the post text
    note: str | None = None  # why there is no text
    structured_json: str | None = Field(
        default=None, sa_type=JsonText
    )  # schema.org JobPosting embedded in the page
    fetched_at: str = Field(sa_type=IsoTime)


class MatchResult(SQLModel, table=True):
    """A provider's answers for one job against one version of the profile. Scores are
    computed from these by code, so new weights need no new provider calls."""

    __tablename__ = "match_result"

    job_id: str = Field(foreign_key="job.id", primary_key=True)
    profile_version: str = Field(primary_key=True)
    provider: str
    answers_json: str = Field(sa_type=JsonText)  # MatchAnswers
    created_at: str = Field(sa_type=IsoTime)


class StatusChange(SQLModel, table=True):
    """Every Status you set in Notion, with when JobRadar noticed: your application funnel."""

    __tablename__ = "status_change"
    __table_args__ = (Index("status_change_user", "user_id", "changed_at"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: str = Field(foreign_key="users.id", default=OWNER)  # who set it
    job_id: str = Field(foreign_key="job.id", index=True)
    status: str
    changed_at: str = Field(sa_type=IsoTime)


class FeedBoard(SQLModel, table=True):
    """A company job board JobRadar watches, and what it saw there last time."""

    __tablename__ = "feed_board"

    key: str = Field(primary_key=True)  # "greenhouse:stripe"
    seen_json: str | None = Field(
        default=None, sa_type=JsonText
    )  # posting ids at the last good check; None: never checked
    jobs_on_board: int = 0  # all postings at the last good check, before filters
    new_total: int = 0  # postings JobRadar passed on since it started watching
    last_checked: str | None = Field(default=None, sa_type=IsoTime)
    last_ok: str | None = Field(default=None, sa_type=IsoTime)
    last_error: str | None = None
    misses: int = 0  # real 404s in a row; other errors never count
    skip_until: str | None = Field(
        default=None, sa_type=IsoTime
    )  # a board that 404s 3 times is retried after 30 days
    latest_json: str | None = Field(
        default=None, sa_type=JsonText
    )  # newest posting seen: title, location, verdict, when


class PageState(StrEnum):
    NEW = "new"  # never read
    WATCHING = "watching"
    BACKING_OFF = "backing_off"  # the site refused (403/429); next read after wait_until
    PAUSED = "paused"  # refused 3 times in a row, or needs a login: `jobradar pages resume`
    BLOCKED = "blocked"  # robots.txt disallows it: not read until `jobradar pages resume`


class WatchedPage(SQLModel, table=True):
    """A web page JobRadar watches for new announcements, and its text at the last read."""

    __tablename__ = "watch_page"

    url: str = Field(primary_key=True)
    name: str
    state: str = PageState.NEW.value
    text: str | None = None  # cleaned main text at the last good read; None: no baseline yet
    last_checked: str | None = Field(default=None, sa_type=IsoTime)
    last_ok: str | None = Field(default=None, sa_type=IsoTime)
    last_changed: str | None = None  # last read that posted something
    last_error: str | None = None
    refusals: int = 0  # 403/429 in a row; other errors never count
    wait_until: str | None = Field(default=None, sa_type=IsoTime)
    posts_total: int = 0


class Setting(SQLModel, table=True):
    """Small bits of state that outlive a run, e.g. the Notion poll cursor."""

    __tablename__ = "setting"

    key: str = Field(primary_key=True)
    value: str


class Alert(SQLModel, table=True):
    """At most one email alert per job and user, ever."""

    __tablename__ = "alert"

    user_id: str = Field(foreign_key="users.id", primary_key=True, default=OWNER)
    job_id: str = Field(foreign_key="job.id", primary_key=True)
    queued_at: str = Field(sa_type=IsoTime)
    sent_at: str | None = Field(default=None, sa_type=IsoTime)
    outcome: str | None = None  # sent | dry_run | capped (daily limit reached)


class UserSetting(SQLModel, table=True):
    """One user's small bits of state, e.g. the day you followed up on a job (`setting` is
    for the app's own)."""

    __tablename__ = "user_settings"

    user_id: str = Field(foreign_key="users.id", primary_key=True)
    key: str = Field(primary_key=True)
    value: str


class Profile(SQLModel, table=True):
    """One user's profile: the same shape as profile.yaml (education, skills, experience,
    projects, …). Resumes and matching read it from here."""

    __tablename__ = "profiles"

    user_id: str = Field(foreign_key="users.id", primary_key=True)
    profile_json: str = Field(sa_type=JsonText)
    source: str | None = None  # the owner's: a hash of the profile.yaml it was copied from
    updated_at: str = Field(sa_type=IsoTime)


class PreferencesRow(SQLModel, table=True):
    """One user's preferences (`config.Preferences`): filters, score thresholds, digest times,
    timezone."""

    __tablename__ = "preferences"

    user_id: str = Field(foreign_key="users.id", primary_key=True)
    preferences_json: str = Field(sa_type=JsonText)
    source: str | None = None  # the owner's: a hash of the config.yaml values it came from
    updated_at: str = Field(sa_type=IsoTime)


class LLMCache(SQLModel, table=True):
    __tablename__ = "llm_cache"

    key: str = Field(primary_key=True)  # sha1(model|prompt_version|input)
    output: str
    cost_inr: float | None = None
    created_at: str = Field(sa_type=IsoTime)


class Role(StrEnum):
    USER = "user"
    ADMIN = "admin"


class Plan(SQLModel, table=True):
    """What a plan allows per day (SAASPLAN.md section 17). Rows, so numbers change without a
    release."""

    __tablename__ = "plans"

    id: str = Field(primary_key=True)  # free | pro
    llm_calls_per_day: int
    resume_builds_per_day: int
    emails_per_day: int
    followed_sources_max: int | None = None  # None: no limit
    api_tokens_max: int


PLANS = (
    Plan(id="free", llm_calls_per_day=100, resume_builds_per_day=5, emails_per_day=20,
         followed_sources_max=50, api_tokens_max=2),
    Plan(id="pro", llm_calls_per_day=1000, resume_builds_per_day=50, emails_per_day=100,
         followed_sources_max=None, api_tokens_max=10),
)  # fmt: skip


class User(SQLModel, table=True):
    """Someone who signs in to the SaaS. Firebase knows who they are (`auth_uid`); everything
    else in JobRadar refers to `id`, so the sign-in provider can change."""

    __tablename__ = "users"
    __table_args__ = (CheckConstraint(_in("role", Role), name="users_role"),)

    id: str = Field(primary_key=True)  # random uuid, hex
    auth_uid: str = Field(unique=True)
    email: str | None = None  # None when they sign in with a phone number
    phone: str | None = None
    name: str | None = None
    role: str = Role.USER.value
    plan_id: str = Field(foreign_key="plans.id", default="free")
    created_at: str = Field(sa_type=IsoTime)
    last_seen_at: str | None = Field(default=None, sa_type=IsoTime)
    deleted_at: str | None = Field(
        default=None, sa_type=IsoTime
    )  # switched off by the admin: sign-in is refused
