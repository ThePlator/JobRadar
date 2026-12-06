from collections import Counter
from pathlib import Path

import pytest

from jobradar.config import BoardRef, load_config
from jobradar.sources.boards import starter
from jobradar.sources.boards.config_edit import EditError

ROOT = Path(__file__).resolve().parents[1]


def test_every_starter_board_is_a_valid_board() -> None:
    boards = starter.load()
    assert len(boards) >= 40
    for b in boards:
        BoardRef.model_validate({"ats": b.ats, "company": b.board, "name": b.name})
        assert "software" in b.roles
        assert set(b.roles) <= set(starter.ROLE_KEYS), b.name
    assert len({(b.ats, b.board.casefold()) for b in boards}) == len(boards)  # no repeats
    assert len({b.name.casefold() for b in boards}) == len(boards)


def test_every_role_has_enough_boards() -> None:
    counts = Counter(role for b in starter.load() for role in b.roles)
    for role in starter.ROLE_KEYS:
        assert counts[role] >= 20, role


@pytest.mark.parametrize(
    ("role", "key"),
    [
        ("Backend Engineer", "backend"),
        ("Full Stack Developer", "fullstack"),
        ("Frontend Developer", "frontend"),
        ("Machine Learning Engineer", "ml"),
        ("AI/ML Engineer", "ml"),
        ("Data Engineer", "data"),
        ("DevOps Engineer", "devops"),
        ("Site Reliability Engineer", "devops"),
        ("Android Developer", "mobile"),
        ("QA Engineer", "qa"),
        ("SDET", "qa"),
        ("Software Engineer", "software"),
        ("Embedded Engineer", "software"),
        ("data", "data"),
    ],
)
def test_role_key(role: str, key: str) -> None:
    assert starter.role_key(role) == key


def test_for_roles_unions_the_roles() -> None:
    ml = {b.name for b in starter.for_roles(["ml"])}
    mobile = {b.name for b in starter.for_roles(["Mobile Developer"])}
    both = {b.name for b in starter.for_roles(["ml", "mobile"])}
    assert both == ml | mobile
    assert "Sarvam AI" in ml and "Sarvam AI" not in mobile
    assert len(starter.for_roles([])) == len(starter.load())  # no roles: every board


def test_freehire_categories_only_narrow_when_every_role_has_one() -> None:
    assert starter.freehire_categories(["Backend Engineer", "Data Engineer"]) == [
        "backend",
        "data_engineering",
    ]
    assert starter.freehire_categories(["Backend Engineer", "QA Engineer"]) == []  # all
    assert starter.freehire_categories([]) == []


def test_adding_to_a_config_without_sources(tmp_path: Path) -> None:
    boards = starter.for_roles(["ml"])
    text, added, already = starter.add_starters("llm:\n  daily_budget_inr: 5\n", boards)
    assert len(added) == len(boards) and already == []
    path = tmp_path / "config.yaml"
    path.write_text(text)
    cfg = load_config(path)
    assert len(cfg.sources.boards.companies) == len(boards)
    assert cfg.llm.daily_budget_inr == 5


def test_adding_twice_adds_nothing_and_keeps_comments(tmp_path: Path) -> None:
    original = (
        "# mine\nsources:\n  telegram:\n    enabled: false  # later\n  boards:\n"
        "    greenhouse:\n      Stripe: stripe   # my favourite\n"
    )
    text, added, already = starter.add_starters(original, starter.for_roles(["backend"]))
    assert "Stripe" in already and "Stripe" not in added
    assert "# mine" in text and "enabled: false  # later" in text and "# my favourite" in text
    again, added_again, _ = starter.add_starters(text, starter.for_roles(["backend"]))
    assert added_again == [] and again == text
    path = tmp_path / "config.yaml"
    path.write_text(text)
    assert len(load_config(path).sources.boards.companies) == len(added) + 1


def test_sources_without_boards_gets_a_boards_section(tmp_path: Path) -> None:
    text, added, _ = starter.add_starters(
        "sources:\n  telegram:\n    enabled: false\nnotion:\n  enabled: false\n",
        starter.for_roles(["qa"]),
    )
    path = tmp_path / "config.yaml"
    path.write_text(text)
    cfg = load_config(path)
    assert len(cfg.sources.boards.companies) == len(added)
    assert not cfg.notion.enabled


def test_a_one_line_sources_is_left_for_the_user() -> None:
    with pytest.raises(EditError, match="one line"):
        starter.add_starters("sources: {telegram: {enabled: false}}\n", starter.load()[:1])


def test_every_starter_board_loads_next_to_the_example_config(tmp_path: Path) -> None:
    text, _, already = starter.add_starters(
        (ROOT / "config.example.yaml").read_text(), list(starter.load())
    )
    assert "Stripe" in already  # the example already watches it
    path = tmp_path / "config.yaml"
    path.write_text(text)
    assert len(load_config(path).sources.boards.companies) >= len(starter.load())
