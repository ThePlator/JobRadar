import stat
from pathlib import Path
from typing import Any

import pytest
import yaml

from jobradar.config import load_config
from jobradar.onboarding import (
    Hooks,
    Paths,
    guided_setup,
    parse_roles,
    read_env,
    set_env,
    set_roles,
)

ROOT = Path(__file__).resolve().parents[1]


class Script:
    """Answers questions by a matching phrase; anything not scripted takes its default."""

    def __init__(self, **answers: Any) -> None:
        self.answers = {k.replace("_", " "): v for k, v in answers.items()}
        self.asked: list[str] = []
        self.said: list[str] = []

    def _find(self, question: str) -> Any:
        self.asked.append(question)
        for phrase, value in self.answers.items():
            if phrase.casefold() in question.replace("_", " ").casefold():
                if isinstance(value, list):  # several tries: one answer each time
                    return value.pop(0) if len(value) > 1 else value[0]
                return value
        return None

    def text(self, question: str, default: str = "") -> str:
        found = self._find(question)
        return default if found is None else str(found)

    def secret(self, question: str) -> str:
        found = self._find(question)
        return "" if found is None else str(found)

    def confirm(self, question: str, default: bool) -> bool:
        found = self._find(question)
        return default if found is None else bool(found)

    def say(self, line: str) -> None:
        self.said.append(line)


class FakeHooks:
    def __init__(self, bad_keys: tuple[str, ...] = (), email_error: str | None = None) -> None:
        self.bad_keys = bad_keys
        self.email_error = email_error
        self.checked: list[str] = []
        self.imported: list[str] = []
        self.chats: list[str | int] = []

    async def check_key(self, model: str, key: str) -> str | None:
        self.checked.append(key)
        return "API key not valid" if key in self.bad_keys else None

    async def import_profile(self, resume: str, out: Path) -> list[str]:
        if not resume.endswith(".pdf"):
            raise ValueError(f"{resume}: use a PDF")
        self.imported.append(resume)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(  # noqa: ASYNC240 (test files only)
            "basics:\n  name: Asha\n  location: Pune, India\neducation:\n"
            "  - degree: B.E.\n    graduation_year: 2027\n"
        )
        return [f"✓ wrote {out}"]

    async def telegram_chats(self, ask: Any) -> list[str | int]:
        return self.chats

    def test_email(self) -> str | None:
        return self.email_error

    async def notion_check(self) -> str | None:
        return None

    def hooks(self) -> Hooks:
        return Hooks(self.check_key, self.import_profile, self.telegram_chats,
                     self.test_email, self.notion_check)  # fmt: skip


def paths(tmp_path: Path) -> Paths:
    return Paths(
        config=tmp_path / "config" / "config.yaml",
        env=tmp_path / ".env",
        profile=tmp_path / "config" / "profile.yaml",
        example_profile=ROOT / "profile.example.yaml",
        example_env=ROOT / ".env.example",
    )


async def test_a_new_user_answers_and_gets_three_working_files(tmp_path: Path) -> None:
    p = paths(tmp_path)
    fake = FakeHooks()
    ask = Script(
        gemini_api_key="AIza-good",
        your_resume="~/resume.pdf",
        pick_numbers="2, 4, Embedded Engineer",
        cities="Pune, Remote",
    )

    answers = await guided_setup(p, ask, fake.hooks(), this_year=2026)

    assert read_env(p.env)["GEMINI_API_KEY"] == "AIza-good"
    assert stat.S_IMODE(p.env.stat().st_mode) == 0o600
    assert "# Only the LLM key is required" in p.env.read_text()  # copied from .env.example
    assert fake.imported == ["~/resume.pdf"]
    config = p.config.read_text()
    assert config.startswith("# Written by `jobradar init`")
    cfg = load_config(p.config)
    assert cfg.filters.batch_years == [2026, 2027]  # from the imported education
    assert cfg.filters.degrees == ["B.E."]
    assert cfg.filters.locations == ["Pune", "Remote"]
    assert not cfg.notion.enabled  # declined: no "add Notion keys" warning at every start
    assert not cfg.sources.telegram.enabled
    assert cfg.notify.dry_run
    assert "telegram" not in yaml.safe_load(config).get("sources", {})  # defaults stay out
    profile = yaml.safe_load(p.profile.read_text())
    assert profile["preferences"]["target_roles"] == [
        "Backend Engineer",
        "Full Stack Developer",
        "Embedded Engineer",
    ]
    assert answers.provider == "gemini"


async def test_a_bad_key_is_asked_again_and_never_saved(tmp_path: Path) -> None:
    p = paths(tmp_path)
    fake = FakeHooks(bad_keys=("wrong",))
    ask = Script(gemini_api_key=["wrong", "right"])
    await guided_setup(p, ask, fake.hooks(), this_year=2026)
    assert fake.checked == ["wrong", "right"]
    assert read_env(p.env)["GEMINI_API_KEY"] == "right"
    assert any("didn't work: API key not valid" in s for s in ask.said)


async def test_groq_switches_both_models(tmp_path: Path) -> None:
    p = paths(tmp_path)
    await guided_setup(p, Script(ai_provider="groq", groq_api_key="gsk"), FakeHooks().hooks(),
                       this_year=2026)  # fmt: skip
    cfg = load_config(p.config)
    assert cfg.llm.providers == {"groq"}
    assert read_env(p.env)["GROQ_API_KEY"] == "gsk"


async def test_a_failed_import_falls_back_to_the_example(tmp_path: Path) -> None:
    p = paths(tmp_path)
    ask = Script(your_resume="resume.docx")
    await guided_setup(p, ask, FakeHooks().hooks(), this_year=2026)
    assert any("Import failed" in s for s in ask.said)
    assert p.profile.read_text().startswith("# Copy to config/profile.yaml")
    assert load_config(p.config)  # setup still finished


async def test_yes_takes_defaults_and_leaves_a_set_up_config_alone(tmp_path: Path) -> None:
    p = paths(tmp_path)
    p.config.parent.mkdir(parents=True)
    original = (
        "# my notes\nsources:\n  telegram:\n    enabled: true\n    chats: [-100123]\n"
        "  boards:\n    greenhouse:\n      Stripe: stripe\n"
        "filters:\n  batch_years: [2025, 2026]\n  degrees: [B.Tech]\n  locations: []\n"
        "matching:\n  branch_strict: true\n"
    )
    p.config.write_text(original)
    p.profile.write_text("basics: {name: A}\npreferences:\n  target_roles: [SDE]  # mine\n")
    set_env(p.env, {"GEMINI_API_KEY": "k"})
    ask = Script()

    await guided_setup(p, ask, FakeHooks().hooks(), yes=True, this_year=2026)

    assert ask.asked == []  # nothing was asked
    assert p.config.read_text() == original  # comments and all
    assert list(p.config.parent.glob("*.bak-*")) == []
    assert p.profile.read_text().endswith("target_roles: [SDE]  # mine\n")


async def test_a_changed_answer_asks_and_keeps_a_copy(tmp_path: Path) -> None:
    p = paths(tmp_path)
    p.config.parent.mkdir(parents=True)
    p.config.write_text("# my notes\nfilters:\n  batch_years: [2025, 2026]\n")
    set_env(p.env, {"GEMINI_API_KEY": "k"})
    ask = Script(graduation_year=["20x6", "2027"])

    await guided_setup(p, ask, FakeHooks().hooks(), this_year=2026)

    assert "Type a year like 2026." in ask.said
    assert any("Save the changes" in q for q in ask.asked)
    assert load_config(p.config).filters.batch_years == [2026, 2027]
    [backup] = p.config.parent.glob("config.yaml.bak-*")
    assert backup.read_text().startswith("# my notes")


async def test_declining_to_save_changes_nothing(tmp_path: Path) -> None:
    p = paths(tmp_path)
    p.config.parent.mkdir(parents=True)
    p.config.write_text("filters:\n  batch_years: [2025, 2026]\n")
    set_env(p.env, {"GEMINI_API_KEY": "k"})
    await guided_setup(p, Script(graduation_year="2027", save_the_changes=False),
                       FakeHooks().hooks(), this_year=2026)  # fmt: skip
    assert p.config.read_text() == "filters:\n  batch_years: [2025, 2026]\n"


async def test_telegram_and_email_add_ons(tmp_path: Path) -> None:
    p = paths(tmp_path)
    fake = FakeHooks()
    fake.chats = [-1001, -1002]
    ask = Script(
        gemini_api_key="k",
        email_you=True,
        your_email_address="me@example.com",
        app_password="abcd efgh",  # noqa: S106 (a made-up test value)
        read_telegram=True,
        tg_api_id="123",
        tg_api_hash="hash",
    )
    await guided_setup(p, ask, fake.hooks(), this_year=2026)
    env = read_env(p.env)
    assert env["EMAIL_APP_PASSWORD"] == "abcdefgh"  # noqa: S105 (Gmail shows it with spaces)
    assert env["TG_API_ID"] == "123"
    cfg = load_config(p.config)
    assert cfg.sources.telegram.enabled and cfg.sources.telegram.chats == [-1001, -1002]
    assert not cfg.notify.dry_run  # the test email went out, so alerts are real now


async def test_a_failed_test_email_keeps_dry_run(tmp_path: Path) -> None:
    p = paths(tmp_path)
    ask = Script(gemini_api_key="k", email_you=True, app_password="x")  # noqa: S106
    await guided_setup(p, ask, FakeHooks(email_error="535 login failed").hooks(), this_year=2026)
    assert load_config(p.config).notify.dry_run
    assert "✗ Test email not sent: 535 login failed" in ask.said


def test_set_env_keeps_comments_and_other_keys(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# keys\nGEMINI_API_KEY=\nTG_API_ID=1\n")
    set_env(env, {"GEMINI_API_KEY": "new", "NOTIFY_TO": "me@example.com"})
    assert env.read_text() == "# keys\nGEMINI_API_KEY=new\nTG_API_ID=1\nNOTIFY_TO=me@example.com\n"


def test_set_roles_edits_the_one_line_list_in_place(tmp_path: Path) -> None:
    profile = tmp_path / "profile.yaml"
    profile.write_text("# mine\nbasics: {name: A}\npreferences:\n  target_roles: [SDE]  # x\n")
    assert set_roles(profile, ["Backend Engineer", "Data: Engineer"])
    assert profile.read_text() == (
        "# mine\nbasics: {name: A}\npreferences:\n"
        "  target_roles: [Backend Engineer, 'Data: Engineer']  # x\n"
    )
    assert not set_roles(profile, ["Backend Engineer", "Data: Engineer"])


def test_set_roles_appends_preferences_when_missing(tmp_path: Path) -> None:
    profile = tmp_path / "profile.yaml"
    profile.write_text("basics: {name: A}\n")
    set_roles(profile, ["QA Engineer"])
    assert yaml.safe_load(profile.read_text())["preferences"] == {"target_roles": ["QA Engineer"]}


@pytest.mark.parametrize(
    ("text", "roles"),
    [
        ("1, 2", ["Software Engineer", "Backend Engineer"]),
        ("2, Embedded Engineer, 2", ["Backend Engineer", "Embedded Engineer"]),
        ("99, ", []),
    ],
)
def test_parse_roles(text: str, roles: list[str]) -> None:
    assert parse_roles(text) == roles


async def test_a_new_user_gets_starter_boards_and_freehire(tmp_path: Path) -> None:
    p = paths(tmp_path)
    ask = Script(gemini_api_key="k", pick_numbers="6")  # Machine Learning Engineer

    await guided_setup(p, ask, FakeHooks().hooks(), this_year=2026)

    cfg = load_config(p.config)
    names = {ref.name for ref in cfg.sources.boards.companies}
    assert "Sarvam AI" in names and "Meesho" in names
    assert cfg.sources.freehire.enabled
    assert cfg.sources.freehire.categories == []  # every category: matching decides what fits
    assert any(q.startswith("Watch ") for q in ask.asked)


async def test_starter_boards_can_be_declined(tmp_path: Path) -> None:
    p = paths(tmp_path)
    await guided_setup(p, Script(gemini_api_key="k", watch=False), FakeHooks().hooks(),
                       this_year=2026)  # fmt: skip
    cfg = load_config(p.config)
    assert cfg.sources.boards.companies == [] and not cfg.sources.freehire.enabled
