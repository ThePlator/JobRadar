from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from jobradar.config import AppConfig, ConfigError, Secrets, Settings
from jobradar.doctor import Check, Probes, run_checks

ROOT = Path(__file__).resolve().parents[1]
FAKE_KEYS = {  # made-up test values
    "email_address": "me@example.com",
    "email_app_password": "pw",
    "notion_token": "t",
    "notion_database_id": "d",
}


def settings(tmp_path: Path, config: dict[str, Any] | None = None, **secrets: str) -> Settings:
    profile = tmp_path / "profile.yaml"
    if not profile.exists():
        profile.write_text((ROOT / "profile.example.yaml").read_text().replace(
            "name: Your Name", "name: Asha"))  # fmt: skip
    base: dict[str, Any] = {
        "matching": {"profile_path": str(profile)},
        "notion": {"enabled": False},
    }
    for key, value in (config or {}).items():
        base[key] = {**base.get(key, {}), **value}
    return Settings(
        config=AppConfig.model_validate(base),
        secrets=Secrets.model_validate({"gemini_api_key": "k", **secrets}),
    )


def probes(tmp_path: Path, **overrides: Any) -> Probes:
    async def ok(*_: Any) -> str | None:
        return None

    values: dict[str, Any] = {
        "check_key": ok,
        "smtp_login": lambda s: None,
        "notion": ok,
        "url": ok,
        "browser": ok,
        "latex": lambda: "tectonic",
        "port_free": lambda host, port: True,
        "session_file": tmp_path / "tg.session",
        "spent_today": lambda s: 2.5,
    }
    values.update(overrides)
    return Probes(**values)


def by_name(checks: list[Check]) -> dict[str, Check]:
    return {c.name: c for c in checks}


async def test_a_fresh_setup_with_only_a_key_is_ready(tmp_path: Path) -> None:
    s = settings(tmp_path)
    checks = by_name(await run_checks(lambda: s, probes(tmp_path)))
    assert [c.name for c in checks.values() if c.status == "fail"] == []
    assert checks["AI model gemini/gemini-flash-lite-latest"].status == "ok"
    assert checks["AI spend today"].detail == "₹2.50 of ₹15"
    assert checks["Email"].status == "off"  # dry run by default
    assert checks["Telegram"].status == "off"
    assert checks["Notion"].status == "off"
    assert checks["Profile"].status == "ok"


async def test_config_that_does_not_load_stops_the_rest(tmp_path: Path) -> None:
    def broken() -> Settings:
        raise ConfigError("config/config.yaml is invalid:\n  - scoring.alert_above: too big")

    [check] = await run_checks(broken, probes(tmp_path))
    assert check.status == "fail" and "too big" in check.detail


async def test_missing_and_rejected_keys_say_where_to_get_one(tmp_path: Path) -> None:
    s = Settings(config=settings(tmp_path).config, secrets=Secrets.model_validate({}))
    checks = by_name(await run_checks(lambda: s, probes(tmp_path)))
    assert checks["AI key"].status == "fail"
    assert "https://aistudio.google.com/apikey" in checks["AI key"].fix
    assert "AI spend today" in checks  # still shown

    async def rejected(model: str, key: str) -> str | None:
        return "API key not valid"

    checks = by_name(await run_checks(lambda: settings(tmp_path),
                                      probes(tmp_path, check_key=rejected)))  # fmt: skip
    assert checks["AI model gemini/gemini-flash-latest"].detail == "API key not valid"


async def test_quick_skips_every_network_check(tmp_path: Path) -> None:
    async def boom(*_: Any) -> str | None:
        raise AssertionError("network used")

    s = settings(tmp_path, {"notify": {"dry_run": False}, "notion": {"enabled": True},
                            "web": {"url": "https://laptop.ts.net"}},
                 **FAKE_KEYS)  # fmt: skip
    p = probes(tmp_path, check_key=boom, notion=boom, url=boom,
               smtp_login=lambda s: (_ for _ in ()).throw(AssertionError("network used")))  # fmt: skip
    checks = by_name(await run_checks(lambda: s, p, quick=True))
    assert checks["AI key"].detail == "set (not tried: --quick)"
    assert checks["Email"].status == "ok" and checks["Notion"].status == "ok"
    assert "Phone address" not in checks


async def test_switched_on_parts_that_are_broken_fail(tmp_path: Path) -> None:
    s = settings(
        tmp_path,
        {"notify": {"dry_run": False}, "notion": {"enabled": True},
         "sources": {"telegram": {"enabled": True, "chats": ["@jobs"]}}},
        tg_api_id="1", tg_api_hash="h", **FAKE_KEYS,
    )  # fmt: skip

    async def notion_down(_: Any) -> str | None:
        return "Notion 401 unauthorized"

    p = probes(tmp_path, smtp_login=lambda s: "login rejected", notion=notion_down)
    checks = by_name(await run_checks(lambda: s, p))
    assert checks["Email"].status == "fail" and "alerts --test" in checks["Email"].fix
    assert checks["Telegram"].detail == "not logged in"
    assert checks["Notion"].status == "fail"
    assert checks["Notion"].detail == "Notion 401 unauthorized"

    (tmp_path / "tg.session").write_text("")
    checks = by_name(await run_checks(lambda: s, p))
    assert checks["Telegram"].status == "ok" and checks["Telegram"].detail == "1 chats"


async def test_profile_problems(tmp_path: Path) -> None:
    (tmp_path / "profile.yaml").write_text("basics: {name: A}\nskills: [Python]\n")
    checks = by_name(await run_checks(lambda: settings(tmp_path), probes(tmp_path)))
    assert checks["Profile"].detail == "no experience or projects"

    missing = settings(tmp_path, {"matching": {"profile_path": str(tmp_path / "none.yaml")}})
    checks = by_name(await run_checks(lambda: missing, probes(tmp_path)))
    assert checks["Profile"].status == "fail" and "profile import" in checks["Profile"].fix


async def test_the_example_profile_is_a_warning(tmp_path: Path) -> None:
    (tmp_path / "profile.yaml").write_text((ROOT / "profile.example.yaml").read_text())
    checks = by_name(await run_checks(lambda: settings(tmp_path), probes(tmp_path)))
    assert checks["Profile"].status == "warn"


async def test_optional_tools_are_warnings_not_failures(tmp_path: Path) -> None:
    async def no_browser() -> str | None:
        return "Playwright isn't installed"

    async def phone_down(url: str) -> str | None:
        return "ConnectError"

    s = settings(tmp_path, {"web": {"url": "https://laptop.ts.net"}})
    p = probes(tmp_path, latex=lambda: None, browser=no_browser, url=phone_down,
               port_free=lambda h, port: False, spent_today=lambda s: 14.0)  # fmt: skip
    checks = await run_checks(lambda: s, p)
    named = by_name(checks)
    assert named["Resume PDFs"].status == "warn" and "Tectonic" in named["Resume PDFs"].fix
    assert named["JavaScript pages"].status == "warn"
    assert named["Phone address"].status == "warn"
    assert "in use" in named["Dashboard"].detail
    assert named["AI spend today"].status == "warn"
    assert not [c for c in checks if c.status == "fail"]


def test_the_command_exits_1_when_something_is_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jobradar import __main__ as cli
    from jobradar import doctor as doc

    monkeypatch.setattr(cli, "load_settings", lambda path: settings(tmp_path))
    monkeypatch.setattr(doc, "spent_today", lambda s: None)
    fake = probes(tmp_path, latex=lambda: None)
    monkeypatch.setattr(doc, "Probes", lambda **kw: fake)
    result = CliRunner().invoke(cli.app, ["doctor", "--quick"])
    assert result.exit_code == 0, result.output
    assert "! Resume PDFs" in result.output and "Ready" in result.output

    monkeypatch.setattr(
        cli, "load_settings",
        lambda path: Settings(config=settings(tmp_path).config, secrets=Secrets()),
    )  # fmt: skip
    result = CliRunner().invoke(cli.app, ["doctor", "--quick"])
    assert result.exit_code == 1
    assert "✗ AI key: GEMINI_API_KEY isn't set" in result.output
    assert "1 to fix: AI key" in result.output
