"""CLI entry point. Commands mirror the LLD; each is wired up in the release noted in PLAN.md."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import typer

from jobradar import __version__, logs
from jobradar.config import ConfigError, Settings, config_path, load_settings

app = typer.Typer(
    name="jobradar",
    help="Watch job channels, rank postings, build tailored resumes, track it all in Notion.",
    no_args_is_help=True,
    add_completion=False,
)

CONFIG_PATH = config_path()


def _not_implemented(release: str) -> None:
    typer.secho(f"Not implemented yet (planned for {release}, see PLAN.md).", fg="yellow", err=True)
    raise typer.Exit(code=1)


def _fail(message: str) -> None:
    typer.secho(message, fg="red", err=True)
    raise typer.Exit(code=2)


def _settings() -> Settings:
    try:
        return load_settings(CONFIG_PATH)
    except ConfigError as e:
        _fail(str(e))
        raise  # unreachable; keeps type checkers happy


def _run(coro: Coroutine[Any, Any, None]) -> None:
    try:
        asyncio.run(coro)
    except ConfigError as e:
        _fail(str(e))
    except KeyboardInterrupt:
        raise typer.Exit(code=130) from None


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"jobradar {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version_callback, is_eager=True, help="Show version."),
    ] = False,
) -> None:
    """JobRadar command-line interface."""


class _TyperAsker:
    def text(self, question: str, default: str = "") -> str:
        return str(typer.prompt(question, default=default, show_default=bool(default)))

    def secret(self, question: str) -> str:
        return str(typer.prompt(question, default="", hide_input=True, show_default=False))

    def confirm(self, question: str, default: bool) -> bool:
        return typer.confirm(question, default=default)

    def say(self, line: str) -> None:
        color = {"✓": "green", "✗": "red", "!": "yellow", "+": "cyan"}.get(line[:1])
        typer.secho(line, fg=color)


def _settings_now() -> Settings:
    """Settings as the files are right now; config defaults while config.yaml doesn't exist."""
    from jobradar.config import AppConfig, Secrets

    if CONFIG_PATH.is_file():
        return _settings()
    return Settings(config=AppConfig.model_validate({}), secrets=Secrets(_env_file=Path(".env")))


async def _import_for_init(resume: str, out: Path) -> list[str]:
    from jobradar import app as application
    from jobradar import profile_import as importer
    from jobradar.llm import LLM

    settings = _settings_now()
    resume_file = Path(os.path.expanduser(resume))  # noqa: ASYNC240  # a prompt's answer
    target = importer.target_path(out, force=False)
    repo, _ = application.open_store()
    imported = await importer.import_resume(
        resume_file, LLM(settings, repo), settings.config.llm.writer_model
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        importer.to_yaml(imported, resume_file, datetime.now(UTC).date()), encoding="utf-8"
    )
    lines = [f"✓ wrote {target} ({imported.bullets} bullets): check every line later"]
    lines += [f"! left out, not in your resume: {d}" for d in imported.dropped]
    if target != out:
        lines.append(f"! {out} already existed and wasn't changed; compare it with {target.name}")
    return lines


async def _telegram_chats(ask: Any) -> list[str | int]:
    from jobradar.sources.telegram import list_chats, make_client, protect_session

    client = make_client(_settings_now())
    ask.say("Telegram login (a code is sent to your Telegram app; nothing is posted):")
    await client.start()  # prompts for phone, code and 2FA password if needed
    try:
        rows = await list_chats(client)
    finally:
        await client.disconnect()
        protect_session()
    if not rows:
        ask.say("! No channels or groups found: join some job channels, then run init again.")
        return []
    for i, (_, kind, title) in enumerate(rows, 1):
        ask.say(f"  {i:>3}. {title} ({kind})")
    picked = ask.text("Numbers of the job channels to read, comma separated", "")
    chosen: list[str | int] = []
    for part in picked.split(","):
        if part.strip().isdigit() and 1 <= int(part) <= len(rows):
            chosen.append(int(rows[int(part) - 1][0]))
    return chosen


def _test_email() -> str | None:
    from jobradar.queue.tasks import PermanentError, RetryableError
    from jobradar.sinks.email_notify import smtp_send, test_email

    settings = _settings_now()
    if missing := settings.missing("email"):
        return "missing " + ", ".join(missing)
    try:
        smtp_send(settings, test_email(settings))
    except (PermanentError, RetryableError) as e:
        return str(e)
    return None


async def _notion_check() -> str | None:
    from jobradar.queue.tasks import PermanentError, RetryableError
    from jobradar.sinks import notion

    try:
        sink = await notion.connect(_settings_now())
    except (ConfigError, PermanentError, RetryableError) as e:
        return str(e)
    await sink.aclose()
    return None


@app.command()
def init(
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Take every default without asking.")
    ] = False,
) -> None:
    """Guided setup: AI key, your profile from your resume, what jobs you want, add-ons."""
    from jobradar import doctor as doc
    from jobradar.config import DEFAULT_ENV_FILE
    from jobradar.onboarding import Hooks, Paths, guided_setup

    paths = Paths(
        config=CONFIG_PATH,
        env=DEFAULT_ENV_FILE,
        profile=_settings_now().config.matching.profile_path,
        example_profile=Path("profile.example.yaml"),
        example_env=Path(".env.example"),
    )
    hooks = Hooks(
        check_key=doc.check_key,
        import_profile=_import_for_init,
        telegram_chats=_telegram_chats,
        test_email=_test_email,
        notion_check=_notion_check,
    )
    typer.echo("Setting up JobRadar. Press Enter to keep the value in [brackets].")
    _run(_guided(guided_setup(paths, _TyperAsker(), hooks, yes=yes)))
    typer.echo("\nChecking the setup (`jobradar doctor` runs this again any time):")
    _doctor(doc.Probes(), quick=True, exit_on_fail=False)
    typer.echo("Start it with `jobradar run`, then open http://127.0.0.1:8080")


async def _guided(setup: Coroutine[Any, Any, Any]) -> None:
    await setup


@app.command()
def run() -> None:
    """Start sources, workers and the scheduler (Ctrl+C to stop)."""
    from jobradar import app as application

    logs.setup()
    _run(application.run(_settings()))


@app.command()
def chats() -> None:
    """List Telegram chats the account can read, with ids to paste into config."""
    settings = _settings()

    async def show() -> None:
        from jobradar.sources.telegram import list_chats, make_client

        client = make_client(settings)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise ConfigError("Not logged in to Telegram. Run `jobradar init` first.")
            rows = await list_chats(client)
        finally:
            await client.disconnect()
        typer.echo(f"{'id':>16}  {'kind':8} title")
        for peer_id, kind, title in rows:
            typer.echo(f"{peer_id:>16}  {kind:8} {title}")
        typer.echo("\nPut ids (or @usernames) under sources.telegram.chats in config.yaml.")

    _run(show())


@app.command()
def add(url: Annotated[str, typer.Argument(help="Job link to process.")]) -> None:
    """Process one link by hand (it shows on the dashboard, and in Notion when that's on)."""
    from jobradar import app as application
    from jobradar.db.models import Platform
    from jobradar.pipeline.ingest import make_emit
    from jobradar.sources.base import IncomingMessage

    settings = _settings()
    logs.setup()

    async def go() -> None:
        if settings.config.notion.enabled:
            settings.require("notion")
        repo, queue = application.open_store()
        msg = IncomingMessage(
            platform=Platform.MANUAL,
            chat_id="cli",
            chat_title="Added by hand",
            message_id=str(time.time_ns()),
            text=url,
            urls=[url],
            posted_at=datetime.now(UTC),
        )
        await make_emit(repo, queue)(msg)
        await application.drain(settings)

    _run(go())
    where = "your Notion Inbox" if settings.config.notion.enabled else "the dashboard"
    typer.secho(f"✓ processed; check {where}", fg="green")


@app.command()
def extract(
    missing: Annotated[
        bool, typer.Option("--missing", help="Queue every listed job that has not been read yet.")
    ] = False,
    compare: Annotated[
        bool,
        typer.Option(
            "--compare", help="Check the free layers against what the LLM extracted earlier."
        ),
    ] = False,
    refetch: Annotated[
        bool,
        typer.Option(
            "--refetch", help="With --compare: download pages again to read their JobPosting data."
        ),
    ] = False,
    examples: Annotated[
        int, typer.Option(help="With --compare: show this many differences per field.")
    ] = 0,
    again: Annotated[
        str | None,
        typer.Option(
            "--again",
            help="Read again every job from this source, as shown in Notion's Source column "
            '(e.g. "Workday · Accenture"); jobs you moved in Notion are left alone.',
        ),
    ] = None,
) -> None:
    """Read jobs listed before extraction existed, or check extraction accuracy."""
    from jobradar import app as application
    from jobradar.pipeline.task_types import FETCH

    if compare:
        from jobradar.extract_check import refetch_pages, render, run_check

        repo, _ = application.open_store()
        if refetch:
            count = asyncio.run(refetch_pages(repo))
            typer.echo(f"Downloaded {count} page(s) again.\n")
        typer.echo(render(run_check(repo), examples))
        return
    if not missing and again is None:
        _fail("Nothing to do: pass --missing, or --again with a source name.")
    settings = _settings()
    repo, queue = application.open_store()
    jobs = repo.jobs_from_source(again) if again else repo.jobs_missing_extraction()
    if again and not jobs:
        _fail(f"No jobs from '{again}' to read again (check the name in Notion's Source column).")
    for job_id in jobs:
        queue.enqueue(FETCH, job_id)
    note = "`jobradar run` reads them from page data and post labels"
    if application.llm_enabled(settings):
        limits = settings.config.llm
        note += (
            ", asking the LLM only when those miss role or company (at most "
            f"{limits.requests_per_minute:g} per minute, within the "
            f"₹{limits.daily_budget_inr:g}/day budget)"
        )
    typer.echo(f"Queued {len(jobs)} job(s). {note}.")


@app.command()
def resume(
    job_id: Annotated[
        str | None,
        typer.Argument(
            help="Job ID (the first 8 characters do), or `review` followed by a job ID or a "
            "company to have that job's resume reviewed."
        ),
    ] = None,
    review_target: Annotated[str | None, typer.Argument(hidden=True)] = None,
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="With `review`: rebuild the resume with the fixes and review it again (at most "
            "2 rounds; about 6 AI calls each).",
        ),
    ] = False,
    plain: Annotated[
        bool, typer.Option("--plain", help="Use profile.yaml as written: no tailoring.")
    ] = False,
    template: Annotated[
        str | None, typer.Option(help="Template name or path to a .tex.j2 file.")
    ] = None,
) -> None:
    """Build a resume for a job now (a new version), or with no job, preview your profile.

    `jobradar resume review <job ID or company>` has a panel of five AI reviewers read that
    job's latest resume (only when you ask: 5 AI calls) and say what to fix, quoting it.
    """
    import json

    if job_id == "review":
        if not review_target:
            _fail("Which job? `jobradar resume review <job ID or company>`, e.g. "
                  "`jobradar resume review stripe`.")  # fmt: skip
            return
        _review(review_target, apply)
        return
    if apply:
        _fail("--apply goes with a review: `jobradar resume review <job> --apply`.")
    if review_target is not None:
        _fail(
            f"Unexpected {review_target!r}: did you mean `jobradar resume review {review_target}`?"
        )

    from jobradar import app as application
    from jobradar.llm import LLM
    from jobradar.profile import load_profile, resume_problems
    from jobradar.queue.tasks import PermanentError, RetryableError
    from jobradar.resume import ats
    from jobradar.resume.build import ResumeBuilder, fit_to_pages
    from jobradar.resume.compile import CompileError
    from jobradar.resume.render import content_from_profile, render
    from jobradar.resume.validate import primary_ids

    settings = _settings()
    out = settings.config.storage.local_dir
    if job_id is None:
        profile = load_profile(settings.config.matching.profile_path)
        if problems := resume_problems(profile):
            _fail("profile.yaml: " + "; ".join(problems))
        pdf = out / "profile_preview.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        content = content_from_profile(profile)
        name = template or settings.config.resume.template
        try:
            render(content, name)
        except ValueError as e:
            _fail(str(e))
        limit = settings.config.resume.max_pages

        async def preview() -> None:
            try:
                pages, printed, dropped = await fit_to_pages(
                    content, name, pdf, limit, primary_ids(profile)
                )
            except CompileError as e:
                _fail(f"{e}\nThe .tex is at {pdf.with_suffix('.tex')}.")
                raise
            typer.echo(f"{pdf} ({pages} page(s)); .tex next to it.")
            _ats_report(ats.check(pdf, printed, [], profile).as_record())
            if dropped:
                typer.echo(
                    f"Left out to fit {limit} page(s), least relevant first: "
                    f"{', '.join(dropped)} (tailored resumes choose per job)."
                )

        _run(preview())
        return

    repo, queue = application.open_store()
    matches = repo.jobs_with_prefix(job_id.strip().lower())
    if len(matches) != 1:
        _fail(f"No job with ID {job_id!r}." if not matches
              else f"{len(matches)} jobs start with {job_id!r}; give more characters.")  # fmt: skip
    llm = LLM(settings, repo) if not plain and application.llm_enabled(settings) else None
    builder = ResumeBuilder(settings, repo, queue, llm)

    async def build() -> None:
        try:
            artifact = await builder.build_job(matches[0], tailored=not plain, template=template)
        except PermanentError as e:
            _fail(str(e))
            raise
        except RetryableError as e:
            _fail(f"Gemini is busy right now ({str(e).splitlines()[0][:120]}). Try again in a "
                  "minute, or use --plain.")  # fmt: skip
            raise
        record = json.loads(artifact.content_json or "{}")
        typer.echo(f"{artifact.local_path} (v{artifact.version}, {record.get('pages')} page(s), "
                   f"{'tailored' if record.get('tailored') else 'as written'})")  # fmt: skip
        for fixed in record.get("fixed", []):
            typer.secho(f"  kept your wording: {fixed}", dim=True)
        _ats_report(record.get("ats") or {})
        typer.echo("Notion's Resume column updates when `jobradar run` is running.")

    _run(build())


def _pick_job(repo: Any, target: str) -> str:
    """A job id from an id prefix or a company name (asks which, when there are several)."""
    if matches := repo.jobs_with_prefix(target.strip().lower()):
        if len(matches) == 1:
            return str(matches[0])
        _fail(f"{len(matches)} jobs start with {target!r}; give more characters.")
    jobs = repo.jobs_at_company(target)
    if not jobs:
        _fail(
            f"No job with ID or company {target!r}. Job IDs are on each job's page and in "
            "`jobradar` emails."
        )
    if len(jobs) == 1:
        return str(jobs[0][0])
    versions = {jid: (a.version if (a := repo.latest_artifact(jid)) else 0) for jid, _, _ in jobs}
    jobs = sorted(jobs, key=lambda j: versions[j[0]] == 0)  # ones with a resume first
    for n, (jid, company, role) in enumerate(jobs, 1):
        has = f"resume v{versions[jid]}" if versions[jid] else "no resume yet"
        typer.echo(f"  {n:>2}. {role or 'Unknown role'} at {company}  ({jid[:8]}, {has})")
    choice = typer.prompt("Which one", type=int)
    if not 1 <= choice <= len(jobs):
        _fail("No job with that number.")
    return str(jobs[choice - 1][0])


def _review(target: str, apply: bool = False) -> None:
    """`jobradar resume review <job>`: the panel's review of that job's latest resume."""
    from jobradar import app as application
    from jobradar.llm import LLM
    from jobradar.profile import load_profile
    from jobradar.queue.tasks import Defer, PermanentError, RetryableError
    from jobradar.resume import review as panel
    from jobradar.resume.ats import pdf_text
    from jobradar.resume.build import ResumeBuilder

    settings = _settings()
    repo, queue = application.open_store()
    job_id = _pick_job(repo, target)
    job = repo.get_job(job_id)
    has_key = not settings.missing("llm")
    if apply and not has_key:
        _fail("Applying fixes needs an AI key: add GEMINI_API_KEY to .env (see docs/SETUP.md).")
    llm = LLM(settings, repo) if has_key else None
    latest = repo.latest_artifact(job_id)
    usable = (
        latest is not None and bool(latest.local_path) and Path(latest.local_path or "").is_file()
    )

    async def go() -> None:
        artifact = latest
        if artifact is None or not usable:
            typer.echo("No resume for this job yet: building one first…")
            try:
                artifact = await ResumeBuilder(settings, repo, queue, llm).build_job(job_id)
            except PermanentError as e:
                _fail(str(e))
                return
        pdf = Path(artifact.local_path or "")
        profile = load_profile(settings.config.matching.profile_path)
        if has_key:
            typer.echo("Five reviewers are reading it (5 AI calls, about half a minute)…")
        try:
            result = await panel.review_resume(
                repo,
                artifact,
                profile,
                llm,
                settings.config.llm.writer_model,
                pdf_text(pdf),
                panel.pdf_pages(pdf),
            )
        except Defer:
            _fail(
                "Today's AI budget is used up (llm.daily_budget_inr), so the reviewers can't "
                "run until midnight. The code checks need no AI: try again tomorrow."
            )
            return
        except RetryableError as e:
            _fail(
                f"The AI is busy right now ({str(e).splitlines()[0][:120]}). Try again in a minute."
            )
            return
        role = (job.role if job else None) or "this job"
        company = f" at {job.company}" if job and job.company else ""
        title = f"{role}{company}"
        if not apply:
            _print_review(result, title, has_key)
            return
        if llm is None:
            return
        typer.echo(f"Resume v{result.version}: score {result.score}, "
                   f"{_blocker_count(result)} blocker(s). Applying the fixes…")  # fmt: skip
        try:
            rounds = await panel.apply_review(
                ResumeBuilder(settings, repo, queue, llm), repo, job_id, profile, llm,
                settings.config.llm.writer_model, result, pdf_text(pdf),
            )  # fmt: skip
        except Defer:
            _fail("Today's AI budget ran out part way; the versions built so far are kept. "
                  "Try again tomorrow.")  # fmt: skip
            return
        except (RetryableError, PermanentError) as e:
            _fail(f"Stopped: {str(e).splitlines()[0][:160]}. The versions built so far are kept.")
            return
        if not rounds:
            typer.echo("Nothing to apply: the review found nothing to change.")
            _print_review(result, title, has_key)
            return
        before = result
        for n, rnd in enumerate(rounds, 1):
            r = rnd.review
            typer.secho(f"\nRound {n}: resume v{r.version}, score {before.score} -> {r.score}, "
                        f"blockers {_blocker_count(before)} -> {_blocker_count(r)}",
                        bold=True)  # fmt: skip
            for old, new in rnd.changed:
                if old:
                    typer.secho(f"  - {old}", fg="red")
                if new:
                    typer.secho(f"  + {new}", fg="green")
            for fixed in rnd.fixed:
                typer.secho(f"  kept your wording: {fixed}", dim=True)
            before = r
        last = rounds[-1].review
        if panel.blocking(last):
            typer.secho(f"\nStill blocking after {len(rounds)} round(s): see below. Fix these "
                        "in profile.yaml or by hand.", fg="yellow")  # fmt: skip
        _print_review(last, title, has_key)

    _run(go())


def _blocker_count(r: Any) -> int:
    return int(len(r.blockers) + sum(f.severity == "blocker" for f in r.findings))


def _print_review(r: Any, title: str, reviewed: bool) -> None:
    typer.secho(f"\nResume v{r.version} for {title}", bold=True)
    typer.echo(f"  {r.pdf}")
    if r.score is not None:
        typer.secho(
            f"\nScore {r.score:g}/10",
            bold=True,
            fg="green" if r.score >= 7.5 else "yellow" if r.score >= 6 else "red",
        )
        typer.echo("  " + ", ".join(f"{name} {score:g}" for name, score in r.scores.items()))
    if r.blockers or any(f.severity == "blocker" for f in r.findings):
        typer.secho("\nFix before you apply:", fg="red", bold=True)
        for b in r.blockers:
            typer.echo(f"  ✗ {b}")
    for f in r.findings:
        color = {"blocker": "red", "major": "yellow"}.get(f.severity)
        typer.secho(f"\n● {f.severity} · {', '.join(f.reviewers)}", fg=color, bold=True)
        typer.echo(f'  "{f.quote}"')
        typer.echo(f"  Problem: {f.problem}")
        typer.echo(f"  Fix: {f.fix}")
    if r.skills_hidden:
        typer.echo(
            "\nYou have these, but the resume doesn't show them: " + ", ".join(r.skills_hidden)
        )
    if r.skills_missing:
        typer.echo(
            "The job asks for these and your profile doesn't list them (add them to "
            "profile.yaml only if they're true): " + ", ".join(r.skills_missing)
        )
    if r.verdicts:
        typer.secho("\nIn one line each:", bold=True)
        for name, verdict in r.verdicts.items():
            typer.echo(f"  {name}: {verdict}")
    for note in r.notes:
        typer.secho(f"! {note}", fg="yellow")
    if r.dropped:
        typer.secho(f"({r.dropped} comment(s) left out: they didn't quote the resume)", dim=True)
    if not reviewed:
        typer.secho(
            "\nOnly the code checks ran: the reviewers need an AI key. Add "
            "GEMINI_API_KEY to .env (see docs/SETUP.md).",
            fg="yellow",
        )
    elif not r.findings and not r.blockers:
        typer.secho("\nNothing to change: the panel is happy with it.", fg="green")


def _ats_report(report: dict[str, Any]) -> None:
    """What hiring software would read from the PDF: problems, and the job's skills on it."""
    if problems := report.get("problems"):
        for problem in problems:
            typer.secho(f"  hiring software: {problem}", fg="yellow")
        typer.secho("  These come from the template, not your profile: fix them in the .tex.j2.",
                    dim=True)  # fmt: skip
    else:
        typer.secho("  ✓ reads cleanly as text: email, phone, dates and words intact", fg="green")
    on, off = report.get("skills_on_resume") or [], report.get("skills_not_on_resume") or []
    if on or off:
        typer.echo(f"  The job's skills you have: {len(on)} of {len(on) + len(off)} on the page"
                   + (f"; not printed: {', '.join(off)}" if off else ""))  # fmt: skip


@app.command()
def retry(
    failed: Annotated[bool, typer.Option("--failed", help="Re-queue failed tasks.")] = False,
) -> None:
    """Re-queue failed tasks; they run on the next `jobradar run`."""
    from jobradar import app as application

    if not failed:
        _fail("Nothing to do: pass --failed to re-queue failed tasks.")
    _, queue = application.open_store()
    count = queue.requeue_failed()
    typer.echo(f"Re-queued {count} failed task(s).")


@app.command()
def doctor(
    quick: Annotated[
        bool, typer.Option("--quick", help="Skip checks over the network (AI key, email, Notion).")
    ] = False,
) -> None:
    """Check that everything is set up, with the fix for each problem."""
    from jobradar import doctor as doc

    _doctor(doc.Probes(spent_today=doc.spent_today), quick=quick, exit_on_fail=True)


def _doctor(probes: Any, quick: bool, exit_on_fail: bool) -> None:
    from jobradar import doctor as doc

    async def go() -> None:
        checks = await doc.run_checks(lambda: load_settings(CONFIG_PATH), probes, quick=quick)
        colors = {"ok": "green", "warn": "yellow", "fail": "red", "off": None}
        for c in checks:
            typer.secho(f"{doc.MARKS[c.status]} {c.name}: {c.detail}", fg=colors[c.status],
                        dim=c.status == "off")  # fmt: skip
            if c.fix:
                typer.echo(f"    {c.fix}")
        failed = [c.name for c in checks if c.status == "fail"]
        if failed:
            typer.secho(f"\n{len(failed)} to fix: {', '.join(failed)}", fg="red")
            if exit_on_fail:
                raise typer.Exit(code=1)
        else:
            typer.secho("\nReady: `jobradar run`.", fg="green")

    _run(go())


profile_app = typer.Typer(help="Your profile.yaml: the facts every resume is built from.")
app.add_typer(profile_app, name="profile")


@profile_app.command("import")
def profile_import(
    resume_file: Annotated[Path, typer.Argument(help="Your resume: a PDF, .txt or .md file.")],
    out: Annotated[
        Path | None, typer.Option(help="Where to write it (default: matching.profile_path).")
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite the profile if it already exists.")
    ] = False,
) -> None:
    """Make a first profile.yaml from your resume (one AI call; check the result after)."""
    from jobradar import app as application
    from jobradar import profile_import as importer
    from jobradar.llm import LLM

    settings = _settings()
    if missing := settings.missing("llm"):
        _fail(f"Importing needs an AI key: add {', '.join(missing)} to .env (see .env.example).")
    target = importer.target_path(out or settings.config.matching.profile_path, force)
    repo, _ = application.open_store()
    llm = LLM(settings, repo)

    async def go() -> None:
        try:
            imported = await importer.import_resume(
                resume_file, llm, settings.config.llm.writer_model
            )
        except importer.ImportFailed as e:
            _fail(str(e))
            raise
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            importer.to_yaml(imported, resume_file, datetime.now(UTC).date()), encoding="utf-8"
        )
        p = imported.profile
        typer.secho(f"✓ wrote {target}", fg="green")
        typer.echo(
            f"  {len(p.get('education', []))} education, "
            f"{sum(len(v) for v in p.get('skills', {}).values())} skills, "
            f"{len(p.get('experience', []))} experience, {len(p.get('projects', []))} projects, "
            f"{imported.bullets} bullets"
        )
        if imported.dropped:
            typer.secho(f"  Left out, not supported by your resume ({len(imported.dropped)}):",
                        fg="yellow")  # fmt: skip
            for line in imported.dropped:
                typer.echo(f"    - {line}")
        if not p["basics"].get("email") or p["basics"]["name"] == "Your Name":
            typer.echo("  Fill in basics (name, email, phone): they weren't found.")
        if target.name != (out or settings.config.matching.profile_path).name:
            typer.echo("  Your profile already existed, so it wasn't changed. Compare the two, "
                       "then copy over what you want (or rerun with --force).")  # fmt: skip
        typer.echo("Check every line, then `jobradar resume` shows it as a PDF.")

    _run(go())


boards_app = typer.Typer(
    help="Company job boards you watch (sources.boards in config).", no_args_is_help=False
)
app.add_typer(boards_app, name="boards")


@boards_app.callback(invoke_without_command=True)
def boards(
    ctx: typer.Context,
    check: Annotated[
        bool,
        typer.Option(
            "--check", help="Read every board once now (the first time records a baseline)."
        ),
    ] = False,
) -> None:
    """Company job boards you watch (sources.boards in config), and how each is doing."""
    if ctx.invoked_subcommand is not None:
        return
    import json

    from jobradar import app as application
    from jobradar.pipeline.ingest import make_emit
    from jobradar.sources.boards.watcher import BoardWatcher

    settings = _settings()
    config = settings.config.sources.boards
    if not config.companies:
        _fail(
            "No boards yet: add sources.boards.companies to config/config.yaml "
            "(see config.example.yaml)."
        )
    repo, queue = application.open_store()
    if check:
        watcher = BoardWatcher(config, repo, queue, make_emit(repo, queue))

        async def read_all() -> None:
            try:
                for ref in config.companies:
                    await watcher.check_board(ref)
            finally:
                await watcher.aclose()

        _run(read_all())
        typer.echo("Read every board. New postings (if any) are queued for `jobradar run`.\n")
    ats_names = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby",
                 "smartrecruiters": "SmartRecruiters", "workday": "Workday",
                 "oracle": "Oracle"}  # fmt: skip
    width = max(len(ref.label.split(" · ", 1)[1]) for ref in config.companies) + 2
    typer.echo(f"  {'':<{width}}{'postings':>8}  {'passed on':>9}  {'last read (UTC)':<16}  status")
    for ats, title in ats_names.items():
        refs = [ref for ref in config.companies if ref.ats == ats]
        if not refs:
            continue
        typer.secho(title, bold=True)
        for ref in refs:
            b = repo.get_board(ref.key)
            if b.skip_until:
                state = f"not found 3 times: check the name (retry {b.skip_until[:10]})"
            elif b.last_error:
                state = b.last_error[:60]
            elif b.seen_json is None:
                state = "not read yet"
            else:
                state = "ok"
            postings = str(len(json.loads(b.seen_json))) if b.seen_json else "-"
            last = (b.last_ok or "")[:16].replace("T", " ")
            name = ref.label.split(" · ", 1)[1]
            typer.echo(f"  {name:<{width}}{postings:>8}  {b.new_total:>9}  {last:<16}  {state}")
            if b.latest_json:
                newest = json.loads(b.latest_json)
                verdict = newest["verdict"]
                mark = "✓ passed" if verdict == "passed" else f"skipped: {verdict}"
                where = f" · {newest['where'][:30]}" if newest.get("where") else ""
                passed = verdict == "passed"
                typer.secho(
                    f"    latest: {newest['title'][:60]}{where}  ({mark})",
                    fg="green" if passed else None,
                    dim=not passed,
                )


@boards_app.command("add")
def boards_add(
    board: Annotated[
        str,
        typer.Argument(
            help="A link to the board (https://job-boards.greenhouse.io/stripe, or a Workday or "
            "Oracle careers link), or the hiring system followed by the board name: "
            "greenhouse stripe"
        ),
    ],
    board_name: Annotated[
        str | None, typer.Argument(help="The board name, when the first argument is the system.")
    ] = None,
    name: Annotated[
        str | None, typer.Option("--name", help="How it shows in Notion and emails.")
    ] = None,
) -> None:
    """Add a board to config.yaml, after checking it exists and what it lists for you."""
    from jobradar.config import _ATS_NAMES, BoardRef, board_from_link, load_config
    from jobradar.sources.boards.base import BoardGone, BoardUnavailable
    from jobradar.sources.boards.config_edit import EditError, add_board
    from jobradar.sources.boards.filters import why_skipped
    from jobradar.sources.boards.readers import READERS
    from jobradar.sources.boards.watcher import USER_AGENT

    try:
        if board_name is None:
            ats, slug = board_from_link(board)
        else:
            ats, slug = board.casefold(), board_name
        ref = BoardRef.model_validate({"ats": ats, "company": slug, "name": name})
    except ValueError as e:
        _fail(
            f"{e}\nUse a board link, or one of {', '.join(_ATS_NAMES)} and the board name, "
            "e.g. `jobradar boards add greenhouse stripe --name Stripe`."
        )
        raise
    slug = ref.label.split(" · ", 1)[1]
    label = name or slug.replace("-", " ").title()
    try:
        before = CONFIG_PATH.read_text()
        after = add_board(before, ref.ats, ref.company, label)
    except (OSError, EditError) as e:
        _fail(str(e))
        raise

    async def read() -> None:
        import httpx

        async with httpx.AsyncClient(
            timeout=20, follow_redirects=False, headers={"User-Agent": USER_AGENT}
        ) as client:
            try:
                postings = await READERS[ref.ats](client, ref.company)
            except BoardGone:
                _fail(f"No {_ATS_NAMES[ref.ats]} board called '{ref.company}' (it answered 404).")
            except BoardUnavailable as e:
                _fail(f"Couldn't read the board right now ({e}); try again in a minute.")
        passing = [p for p in postings if why_skipped(p.title, p.location, p.level) is None]
        typer.echo(
            f"{_ATS_NAMES[ref.ats]} · {label}: {len(postings)} postings now, "
            f"{len(passing)} pass your filters (India or remote, tech, not senior)."
        )
        for p in passing[:5]:
            typer.echo(f"  {p.title[:70]} · {p.location[:40]}")

    _run(read())
    CONFIG_PATH.write_text(after)
    try:
        load_config(CONFIG_PATH)
    except ConfigError as e:
        CONFIG_PATH.write_text(before)
        _fail(f"Left config.yaml unchanged: {e}")
    typer.secho(f"Added to {CONFIG_PATH} under {ref.ats}.", fg="green")
    typer.echo(
        "Restart `jobradar run` to start watching it. Its first read records what's there "
        "now: you're alerted only about postings that appear after that."
    )


@boards_app.command("starter")
def boards_starter(
    roles: Annotated[
        list[str] | None,
        typer.Argument(
            help="Roles, e.g. backend data (or Backend Engineer). Default: your profile's "
            "target_roles."
        ),
    ] = None,
    show: Annotated[bool, typer.Option("--list", help="Only list them; change nothing.")] = False,
) -> None:
    """Add ready-made company boards that hire for your roles (boards you have are skipped)."""
    from jobradar.config import load_config
    from jobradar.profile import load_profile
    from jobradar.sources.boards import starter
    from jobradar.sources.boards.config_edit import EditError

    settings = _settings()
    if not roles:
        try:
            prefs = load_profile(settings.config.matching.profile_path).get("preferences") or {}
        except ConfigError:
            prefs = {}
        roles = [str(r) for r in prefs.get("target_roles") or []] or ["software"]
    boards = starter.for_roles(roles)
    keys = sorted({starter.role_key(r) for r in roles})
    typer.echo(f"{len(boards)} starter boards for {', '.join(keys)}:")
    if show:
        for b in boards:
            typer.echo(f"  {b.name} ({b.ats})")
        return
    before = CONFIG_PATH.read_text()
    try:
        after, added, already = starter.add_starters(before, boards)
    except EditError as e:
        _fail(str(e))
        raise
    CONFIG_PATH.write_text(after)
    try:
        load_config(CONFIG_PATH)
    except ConfigError as e:
        CONFIG_PATH.write_text(before)  # put it back exactly as it was
        _fail(f"config.yaml left as it was: {e}")
    for name in added:
        typer.secho(f"  + {name}", fg="green")
    typer.echo(f"Added {len(added)}; {len(already)} you already watch.")
    if added:
        typer.echo("They're read at the next `jobradar run` (restart it if it's running).")


@boards_app.command("remove")
def boards_remove(
    board: Annotated[str, typer.Argument(help="Its name, board name, or link.")],
    ats: Annotated[
        str | None, typer.Option("--ats", help="Hiring system, if the name is in several.")
    ] = None,
) -> None:
    """Stop watching a board: removes its line from config.yaml."""
    from jobradar.config import load_config
    from jobradar.sources.boards.config_edit import EditError, remove_board

    try:
        before = CONFIG_PATH.read_text()
        after, section, name = remove_board(before, board, ats)
    except (OSError, EditError, ValueError) as e:
        _fail(str(e))
        raise
    CONFIG_PATH.write_text(after)
    try:
        load_config(CONFIG_PATH)
    except ConfigError as e:
        CONFIG_PATH.write_text(before)
        _fail(f"Left config.yaml unchanged: {e}")
    typer.secho(f"Removed {name} ({section}) from {CONFIG_PATH}.", fg="green")
    typer.echo("Restart `jobradar run` to stop reading it. Jobs it found stay in Notion.")


pages_app = typer.Typer(
    help="Web pages you watch for announcements, such as hiring-drive pages (sources.pages).",
    no_args_is_help=False,
)
app.add_typer(pages_app, name="pages")


def _page_watcher(settings: Settings) -> Any:
    from jobradar import app as application
    from jobradar.pipeline.fetch import Fetcher
    from jobradar.pipeline.ingest import make_emit
    from jobradar.sources.pages.watcher import PageWatcher

    repo, queue = application.open_store()
    return PageWatcher(
        settings.config.sources.pages, repo, queue, make_emit(repo, queue), Fetcher()
    )


@pages_app.callback(invoke_without_command=True)
def pages(
    ctx: typer.Context,
    check: Annotated[
        bool,
        typer.Option(
            "--check", help="Read every page once now (the first time records a baseline)."
        ),
    ] = False,
) -> None:
    """Pages you watch (sources.pages in config), and how each is doing."""
    if ctx.invoked_subcommand is not None:
        return
    settings = _settings()
    watch = settings.config.sources.pages.watch
    if not watch:
        _fail("No pages yet: `jobradar pages add <name> <url>` adds one.")
    watcher = _page_watcher(settings)
    if check:

        async def read_all() -> None:
            try:
                for name, url in watch.items():
                    await watcher.check_page(name, url)
            finally:
                await watcher.fetcher.aclose()

        _run(read_all())
        typer.echo("Read every page. New announcements (if any) are queued for `jobradar run`.\n")
    width = max(len(name) for name in watch) + 2
    typer.echo(f"  {'':<{width}}{'posts':>5}  {'last read (UTC)':<16}  {'last change':<16}  state")
    for name, url in watch.items():
        p = watcher.repo.get_watched_page(url, name)
        state = p.state.replace("_", " ")
        if p.state == "backing_off" and p.wait_until:
            state += f" until {p.wait_until[11:16]}"
        if p.state == "new":
            state = "not read yet"
        last = (p.last_ok or "")[:16].replace("T", " ")
        changed = (p.last_changed or "")[:16].replace("T", " ")
        typer.echo(f"  {name:<{width}}{p.posts_total:>5}  {last:<16}  {changed:<16}  {state}")
        if p.last_error:
            typer.secho(f"    {p.last_error[:90]}", dim=True)
        typer.secho(f"    {url}", dim=True)


@pages_app.command("add")
def pages_add(
    name: Annotated[str, typer.Argument(help="How it shows in Notion and emails.")],
    url: Annotated[str, typer.Argument(help="The page's address (https://…).")],
) -> None:
    """Watch a page: checks robots.txt, reads it once, then adds it to config.yaml."""
    from jobradar.config import load_config
    from jobradar.pipeline.fetch import Fetcher
    from jobradar.sources.boards.config_edit import EditError
    from jobradar.sources.pages.config_edit import add_page

    url = url.strip().split("#")[0]
    if not url.startswith(("https://", "http://")):
        _fail("Give the full address, starting with https://")
    try:
        before = CONFIG_PATH.read_text()
        after = add_page(before, name, url)
    except (OSError, EditError) as e:
        _fail(str(e))
        raise

    async def read() -> None:
        fetcher = Fetcher()
        try:
            page = await fetcher.fetch(url, links=True)
        finally:
            await fetcher.aclose()
        if page.text is None:
            _fail(f"Can't watch it: {page.note or 'no readable text'}.")
        lines = [line for line in (page.text or "").splitlines() if line.strip()]
        typer.echo(f"{name}: {len(lines)} lines of text now. A sample:")
        for line in lines[:5]:
            typer.echo(f"  {line[:90]}")

    _run(read())
    CONFIG_PATH.write_text(after)
    try:
        load_config(CONFIG_PATH)
    except ConfigError as e:
        CONFIG_PATH.write_text(before)
        _fail(f"Left config.yaml unchanged: {e}")
    typer.secho(f"Added to {CONFIG_PATH} under sources.pages.watch.", fg="green")
    typer.echo(
        "Restart `jobradar run` to start watching it. Its first read records what's there "
        "now: you're alerted only about what's added after that."
    )


@pages_app.command("remove")
def pages_remove(name: Annotated[str, typer.Argument(help="Its name or address.")]) -> None:
    """Stop watching a page: removes its line from config.yaml."""
    from jobradar.config import load_config
    from jobradar.sources.boards.config_edit import EditError
    from jobradar.sources.pages.config_edit import remove_page

    try:
        before = CONFIG_PATH.read_text()
        after, removed = remove_page(before, name)
    except (OSError, EditError) as e:
        _fail(str(e))
        raise
    CONFIG_PATH.write_text(after)
    try:
        load_config(CONFIG_PATH)
    except ConfigError as e:
        CONFIG_PATH.write_text(before)
        _fail(f"Left config.yaml unchanged: {e}")
    typer.secho(f"Removed {removed} from {CONFIG_PATH}.", fg="green")
    typer.echo("Restart `jobradar run` to stop reading it. Jobs it found stay in Notion.")


@pages_app.command("resume")
def pages_resume(name: Annotated[str, typer.Argument(help="Its name or address.")]) -> None:
    """Watch a paused or blocked page again from its next turn."""
    settings = _settings()
    watch = settings.config.sources.pages.watch
    url = watch.get(name) or next(
        (u for n, u in watch.items() if name.casefold() in (n.casefold(), u)), None
    )
    if url is None:
        _fail(f"No page '{name}' in config.yaml; `jobradar pages` lists them.")
        raise typer.Exit(2)
    if _page_watcher(settings).resume(url):
        typer.secho(f"{name} will be read again on its next turn.", fg="green")
    else:
        typer.echo(f"{name} isn't paused or blocked; nothing to do.")


@app.command()
def freehire(
    check: Annotated[
        bool,
        typer.Option(
            "--check", help="Read the search once now (the first time records a baseline)."
        ),
    ] = False,
) -> None:
    """freehire.me's job search (sources.freehire): how it's doing."""
    import json

    from jobradar import app as application
    from jobradar.pipeline.ingest import make_emit
    from jobradar.sources.boards.freehire import KEY, FreehireWatcher

    settings = _settings()
    config = settings.config.sources.freehire
    repo, queue = application.open_store()
    if check:
        watcher = FreehireWatcher(config, repo, queue, make_emit(repo, queue))

        async def read() -> None:
            try:
                passed = await watcher.check()
            finally:
                await watcher.aclose()
            typer.echo(f"Read the search; {passed} new posting(s) queued for `jobradar run`.\n")

        _run(read())
    board = repo.get_board(KEY)
    where = ", ".join(config.countries)
    typer.echo(
        f"freehire: {'on' if config.enabled else 'off (sources.freehire.enabled)'} · "
        f"{where} · {', '.join(config.seniority)} · every {config.every_minutes} min"
    )
    if board.seen_json is None:
        typer.echo("  not read yet")
        return
    last = (board.last_ok or "")[:16].replace("T", " ")
    typer.echo(f"  last read (UTC) {last} · {board.jobs_on_board} in the search · "
               f"{board.new_total} passed on so far")  # fmt: skip
    if board.last_error:
        typer.secho(f"  {board.last_error[:100]}", fg="yellow")
    if board.latest_json:
        newest = json.loads(board.latest_json)
        mark = "✓ passed" if newest["verdict"] == "passed" else f"skipped: {newest['verdict']}"
        line = f"  latest: {newest['title'][:60]} · {newest['where'][:30]}  ({mark})"
        typer.secho(line, dim=True)


@app.command()
def alerts(
    test: Annotated[
        bool, typer.Option("--test", help="Send yourself one test email, even in dry run.")
    ] = False,
) -> None:
    """Email alert tools."""
    from jobradar.queue.tasks import PermanentError, RetryableError
    from jobradar.sinks.email_notify import smtp_send, test_email

    if not test:
        _fail("Nothing to do: pass --test to send yourself a test email.")
    settings = _settings()
    if missing := settings.missing("email"):
        _fail("Add to .env first: " + ", ".join(missing))
    msg = test_email(settings)
    try:
        smtp_send(settings, msg)
    except (PermanentError, RetryableError) as e:
        _fail(f"Not sent: {e}")
    mode = (
        "dry run is on: real alerts are saved to data/alerts/ instead"
        if (settings.config.notify.dry_run)
        else "alerts are on"
    )
    typer.secho(f"✓ test email sent to {msg['To']} ({mode})", fg="green")


@app.command()
def digest(
    now: Annotated[
        bool, typer.Option("--now", help="Send the digest for the current window right away.")
    ] = False,
) -> None:
    """Morning and evening summary email (sent automatically by `jobradar run`)."""
    from jobradar import app as application
    from jobradar.queue.tasks import PermanentError, RetryableError
    from jobradar.sinks.digest import Digest

    if not now:
        _fail("Nothing to do: pass --now to send the digest for the current window.")
    settings = _settings()
    if not settings.config.notify.dry_run and (missing := settings.missing("email")):
        _fail("Add to .env first: " + ", ".join(missing))
    repo, queue = application.open_store()
    try:
        outcome = asyncio.run(Digest(settings, repo, queue).send_now())
    except (PermanentError, RetryableError) as e:
        _fail(f"Not sent: {e}")
    typer.secho(f"✓ {outcome}", fg="green")


@app.command()
def followups(
    now: Annotated[
        bool, typer.Option("--now", help="Email the follow-ups that are due right away.")
    ] = False,
) -> None:
    """Jobs you set to Applied: days without a reply and when a follow-up draft is due."""
    from jobradar import app as application
    from jobradar.queue.tasks import PermanentError, RetryableError
    from jobradar.sinks.followups import MAX_REMINDERS, QUIET_AFTER, FollowUpReminder

    settings = _settings()
    notify = settings.config.notify
    repo, queue = application.open_store()
    reminder = FollowUpReminder(settings, repo, queue)
    jobs = repo.jobs_applied()
    if not jobs:
        typer.echo("No job has Status Applied in Notion yet (JobRadar reads it every 2 minutes "
                   "while `jobradar run` is running).")  # fmt: skip
        return
    clock = datetime.now(UTC)
    typer.echo(f"Follow-up drafts come {notify.followup_after_days} days after Applied (or your "
               f"Followed Up date) with no reply, at most {MAX_REMINDERS} per job.")  # fmt: skip
    for job in jobs:
        applied, since, sent = reminder.status(job)
        quiet = (clock - since).days
        next_at = since + reminder.after
        if sent >= MAX_REMINDERS:
            when = f"done: {sent} follow-ups sent"
        elif clock - since > QUIET_AFTER:
            when = f"quiet for {quiet} days: no more reminders"
        elif next_at <= clock:
            when = "due now"
        else:
            when = f"next draft {next_at.astimezone(notify.tz):%d %b}"
        role = f"{job.role or 'Role not stated'} @ {job.company or '?'}"
        typer.echo(f"  {job.id[:8]}  {role[:48]:<48}  applied "
                   f"{applied.astimezone(notify.tz):%d %b}  {when}")  # fmt: skip
    if not now:
        return
    if not notify.followups:
        _fail("notify.followups is false in config.yaml.")
    if not notify.dry_run and (missing := settings.missing("email")):
        _fail("Add to .env first: " + ", ".join(missing))
    try:
        outcome = asyncio.run(reminder.check_now())
    except (PermanentError, RetryableError) as e:
        _fail(f"Not sent: {e}")
    typer.secho(f"✓ {outcome}", fg="green")


@app.command()
def replies(
    check: Annotated[
        bool, typer.Option("--check", help="Read the inbox now and act on button emails.")
    ] = False,
) -> None:
    """The "I applied" / "Not interested" / "I followed up" buttons in JobRadar's emails."""
    from jobradar import app as application
    from jobradar.queue.tasks import PermanentError, RetryableError
    from jobradar.sinks.company_replies import CompanyReplies
    from jobradar.sinks.email_actions import Actions, ReplyReader

    settings = _settings()
    repo, queue = application.open_store()
    actions = Actions.load(settings, repo)
    if actions is None:
        _fail("Email buttons are off: set notify.email_actions: true and EMAIL_ADDRESS in .env.")
        return
    if missing := settings.missing("email"):
        _fail("Add to .env first: " + ", ".join(missing))
    typer.echo(f"Buttons open an email to {actions.address}. While `jobradar run` is running, "
               "it reads the inbox every 2 minutes and updates the job and Notion.")  # fmt: skip
    if not check:
        typer.echo("Run with --check to read the inbox now.")
        return
    try:
        companies = (CompanyReplies(settings, repo, actions)
                     if settings.config.notify.company_replies else None)  # fmt: skip
        done = asyncio.run(
            ReplyReader(settings, repo, queue, actions, companies=companies).check_now()
        )
    except (PermanentError, RetryableError) as e:
        _fail(str(e))
    for line in done:
        typer.secho(f"  ✓ {line}", fg="green")
    typer.echo(f"{len(done)} button email(s) acted on. Notion updates when `jobradar run` runs."
               if done else "No new button emails in the last 7 days.")  # fmt: skip


@app.command()
def skills(days: Annotated[int, typer.Option(help="Look back this many days.")] = 7) -> None:
    """Skills your good matches asked for that your profile doesn't list."""
    from jobradar import app as application
    from jobradar.pipeline.skill_gaps import skill_gaps
    from jobradar.profile import load_profile, skill_warnings

    settings = _settings()
    profile = load_profile(settings.config.matching.profile_path)
    for warning in skill_warnings(profile):
        typer.secho(f"profile.yaml: {warning}", fg="yellow")
    repo, _ = application.open_store()
    alert_above = settings.config.scoring.alert_above
    since = datetime.now(UTC) - timedelta(days=days)
    gaps, looked_at = skill_gaps(repo, profile, since, alert_above, top=15)
    typer.echo(f"{looked_at} good matches (score {alert_above}+) in the last {days} days. "
               "Skills they name that your profile doesn't list:")  # fmt: skip
    if not gaps:
        typer.echo("  none named by two or more jobs.")
        return
    width = max(len(g.name) for g in gaps)
    for g in gaps:
        typer.echo(f"  {g.name:<{width}}  {'█' * min(g.jobs, 40)} {g.jobs}")
    typer.echo("Already know one? Add it to skills in profile.yaml, so matching counts it.")


@app.command()
def sources() -> None:
    """Each chat, board or page you applied from, and how many reached the next round."""
    from jobradar import app as application
    from jobradar.by_source import by_source, render

    repo, _ = application.open_store()
    typer.echo(render(by_source(repo)))


@app.command()
def web() -> None:
    """Your jobs and applications on a page: http://127.0.0.1:8080 (Ctrl+C to stop)."""
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401
    except ImportError:
        _fail(
            "The dashboard needs the web extra: uv sync --extra web "
            "(or pip install 'jobradar-agent[web]')"
        )
    from jobradar import app as application
    from jobradar.web.server import NoFreePort, serve

    logs.setup()
    settings = _settings()
    repo, queue = application.open_store()
    try:
        _run(serve(settings, repo, queue))
    except NoFreePort as e:
        _fail(str(e))


@app.command()
def stats(days: Annotated[int, typer.Option(help="Window in days.")] = 7) -> None:
    """Posts received, jobs created, reposts merged and likely duplicates."""
    from jobradar import app as application
    from jobradar.stats import build_report, render

    settings = _settings()
    repo, _ = application.open_store()
    typer.echo(render(build_report(repo, days, alert_above=settings.config.scoring.alert_above)))


if __name__ == "__main__":
    app()
