from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
import yaml
from fastapi.testclient import TestClient

from jobradar.config import AppConfig, Secrets, Settings, load_config
from jobradar.db.repo import Repo
from jobradar.web import app as web_app
from jobradar.web.app import create_app
from jobradar.web.profile_form import _split, profile_from_form
from tests.conftest import FakeClock
from tests.fakes import FakeCompletion
from tests.test_profile_import import DRAFT, RESUME

ROOT = Path(__file__).resolve().parents[1]
FORM = {"content-type": "application/x-www-form-urlencoded"}


class Fields(HTMLParser):
    """Every field of the page's first form with this action, as a browser would send it."""

    def __init__(self, action: str) -> None:
        super().__init__()
        self.action, self.inside, self.textarea = action, False, None
        self.pairs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "form":
            self.inside = a.get("action") == self.action
        elif self.inside and tag == "input" and a.get("name"):
            if a.get("type") == "checkbox" and "checked" not in a:
                return
            self.pairs.append((a["name"], a.get("value", "")))
        elif self.inside and tag == "textarea":
            self.textarea = a["name"]
            self.pairs.append((a["name"], ""))

    def handle_data(self, data: str) -> None:
        if self.textarea:
            name, value = self.pairs[-1]
            self.pairs[-1] = (name, value + data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "textarea":
            self.textarea = None
        elif tag == "form":
            self.inside = False


def fields(html: str, action: str) -> list[tuple[str, str]]:
    parser = Fields(action)
    parser.feed(html)
    return parser.pairs


def setup(tmp_path: Path, repo: Repo, clock: FakeClock, profile: str | None = "example",
          **secrets: str) -> tuple[TestClient, Path, Path]:  # fmt: skip
    path = tmp_path / "profile.yaml"
    if profile == "example":
        path.write_text((ROOT / "profile.example.yaml").read_text())
    config = tmp_path / "config.yaml"
    config.write_text("# mine\nsources:\n  telegram:\n    enabled: false\n")
    s = Settings(
        config=AppConfig.model_validate(
            {"matching": {"profile_path": str(path)}, "notion": {"enabled": False}}
        ),
        secrets=Secrets.model_validate(secrets),
    )
    app = create_app(s, repo, clock, config_file=config)
    return TestClient(app, base_url="http://127.0.0.1:8080"), path, config


def token(repo: Repo) -> str:
    return repo.get_setting("web_token") or ""


# ---- Profile -----------------------------------------------------------------------------


def test_saving_the_profile_unchanged_keeps_every_fact(
    tmp_path: Path, repo: Repo, clock: FakeClock
) -> None:
    client, path, _ = setup(tmp_path, repo, clock)
    before = yaml.safe_load(path.read_text())
    sent = fields(client.get("/profile").text, "/profile")
    out = client.post("/profile", content=urlencode(sent), headers=FORM, follow_redirects=False)
    assert out.status_code == 303
    assert yaml.safe_load(path.read_text()) == before
    [backup] = tmp_path.glob("profile.yaml.bak-*")
    assert backup.read_text() == (ROOT / "profile.example.yaml").read_text()
    page = client.get(out.headers["location"]).text
    assert "Saved (the old one is profile.yaml.bak-" in page
    assert "Saved (the old one" not in client.get(out.headers["location"]).text  # shown once


def test_edits_keep_ids_and_give_new_ones(tmp_path: Path, repo: Repo, clock: FakeClock) -> None:
    client, path, _ = setup(tmp_path, repo, clock)
    sent = dict(fields(client.get("/profile").text, "/profile"))
    assert sent["exp-0-id"] == "intern-example-labs" and sent["exp-0-b-0-id"] == "el-1"
    sent["exp-0-b-0-text"] = "Built a **REST API** in FastAPI."  # edited
    sent["exp-0-b-1-text"] = ""  # emptied: removed
    sent["exp-0-b-4-text"] = "Wrote the **runbook** for on-call."  # first empty box: added
    sent["exp-0-b-4-tags"] = "docs, ops"
    sent["exp-2-title"] = "Research Intern"  # the empty "add one" item
    sent["exp-2-company"] = "IIT Labs"
    sent["exp-2-b-0-text"] = "Ran **experiments** on 3 datasets."
    sent["prj-1-remove"] = "1"
    sent.pop("prj-2-on_resume", None)
    del sent["exp-1-on_resume"]  # unticked: kept, but off resumes
    client.post("/profile", content=urlencode(sent), headers=FORM)

    p = yaml.safe_load(path.read_text())
    first, second, new = p["experience"]
    assert [b["id"] for b in first["bullets"]] == ["el-1", "el-3", "el-4", "el-5"]
    assert first["bullets"][0] == {"id": "el-1", "text": "Built a **REST API** in FastAPI.",
                                   "tags": ["python", "fastapi", "postgresql", "backend",
                                            "rest-api"]}  # fmt: skip
    assert first["bullets"][3]["tags"] == ["docs", "ops"]
    assert second["on_resume"] is False and second["id"] == "intern-northwind"
    assert new["id"] == "exp-iit-labs" and new["bullets"][0]["id"] == "il-1"
    assert [x["id"] for x in p["projects"]] == ["jobradar", "split-cli"]  # campus-events removed
    assert p["projects"][0]["primary"] is True
    assert p["answers"]["notice_period"] == "Immediate"  # not on the form: kept as it was


def test_a_profile_with_problems_is_not_saved(tmp_path: Path, repo: Repo, clock: FakeClock) -> None:
    client, path, _ = setup(tmp_path, repo, clock)
    before = path.read_text()
    sent = dict(fields(client.get("/profile").text, "/profile"))
    sent["b_name"] = ""
    out = client.post("/profile", content=urlencode(sent), headers=FORM)
    assert out.status_code == 400 and "basics.name is missing" in out.text
    assert "Not saved yet" in out.text and 'value="Example Labs"' in out.text  # edits kept
    assert path.read_text() == before


def test_profile_posts_need_the_page_token(tmp_path: Path, repo: Repo, clock: FakeClock) -> None:
    client, _, _ = setup(tmp_path, repo, clock)
    sent = fields(client.get("/profile").text, "/profile")
    no_token = [(k, v) for k, v in sent if k != "token"]
    assert client.post("/profile", content=urlencode(no_token), headers=FORM).status_code == 403
    elsewhere = FORM | {"origin": "https://evil.example"}
    assert client.post("/profile", content=urlencode(sent), headers=elsewhere).status_code == 403
    # a plain form post sends Origin: null (the pages use Referrer-Policy: no-referrer)
    plain = FORM | {"origin": "null"}
    out = client.post("/profile", content=urlencode(sent), headers=plain, follow_redirects=False)
    assert out.status_code == 303
    huge = urlencode([*sent, ("summary", "x" * 300_000)])
    assert client.post("/profile", content=huge, headers=FORM).status_code == 413


def test_no_profile_sends_you_to_setup(tmp_path: Path, repo: Repo, clock: FakeClock) -> None:
    client, _, _ = setup(tmp_path, repo, clock, profile=None)
    for page in ("/", "/profile"):
        out = client.get(page, follow_redirects=False)
        assert out.status_code == 303 and out.headers["location"] == "/setup"
    page = client.get("/setup").text
    assert "Read my resume" in page
    assert "put <code>GEMINI_API_KEY=&lt;your key&gt;</code> in the <code>.env</code>" in page
    assert 'href="/profile" aria-current="page"' in page  # Profile is lit in the nav


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("Python, Java", ["Python", "Java"]),
        ("ML (training, evaluation), SQL", ["ML (training, evaluation)", "SQL"]),
        ("a, , b,", ["a", "b"]),
    ],
)
def test_split_keeps_commas_inside_brackets(text: str, names: list[str]) -> None:
    assert _split(text) == names


def test_skills_lines_round_trip() -> None:
    original = {"basics": {"name": "A"}, "skills": {"languages": ["Python", "C (basics, pointers)"],
                                                    "additional": ["Git"]}}  # fmt: skip
    form = {"b_name": ["A"], "skills": ["languages: Python, C (basics, pointers)\nadditional: Git"]}
    assert profile_from_form(original, form)["skills"] == original["skills"]


# ---- Setup -------------------------------------------------------------------------------


@pytest.fixture
def fake_llm(monkeypatch: pytest.MonkeyPatch) -> FakeCompletion:
    from jobradar.llm import LLM

    fake = FakeCompletion(DRAFT)
    monkeypatch.setattr(web_app, "LLM", lambda s, r, c: LLM(s, r, clock=c, completion=fake))
    return fake


def upload(client: TestClient, repo: Repo, data: bytes, name: str = "resume.txt",
           **headers: str) -> Any:  # fmt: skip
    return client.post("/setup/resume", content=data,
                       headers={"x-jobradar-token": token(repo), "x-filename": name,
                                "content-type": "application/octet-stream", **headers})  # fmt: skip


def test_a_resume_upload_makes_the_profile(
    tmp_path: Path, repo: Repo, clock: FakeClock, fake_llm: FakeCompletion
) -> None:
    client, path, _ = setup(tmp_path, repo, clock, profile=None, gemini_api_key="k")
    out = upload(client, repo, RESUME.encode(), name="My%20resume.txt")
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["ok"] and body["bullets"] == 3
    assert any("Rust" in d for d in body["dropped"])
    assert path.read_text().startswith("# Imported from My resume.txt")
    assert "priya" not in fake_llm.calls[0]["messages"][0]["content"].casefold()
    assert list(tmp_path.glob("*.txt")) == []  # the upload itself was never saved
    again = upload(client, repo, RESUME.encode())
    assert again.status_code == 409 and "already have a profile" in again.json()["message"]


def test_resume_uploads_are_checked(tmp_path: Path, repo: Repo, clock: FakeClock) -> None:
    client, _, _ = setup(tmp_path, repo, clock, profile=None)
    no_key = upload(client, repo, RESUME.encode())
    assert no_key.status_code == 409 and "GEMINI_API_KEY" in no_key.json()["message"]
    client, _, _ = setup(tmp_path, repo, clock, profile=None, gemini_api_key="k")
    forged = client.post("/setup/resume", content=b"x", headers={"x-jobradar-token": "nope"})
    assert forged.status_code == 403
    big = upload(client, repo, b"x" * (5 * 1024 * 1024 + 1))
    assert big.status_code == 413
    fake_pdf = upload(client, repo, b"not a pdf" * 10, name="resume.pdf")
    assert fake_pdf.status_code == 422 and "isn't a PDF" in fake_pdf.json()["message"]
    word = upload(client, repo, b"PK...", name="resume.docx")
    assert word.status_code == 422 and "save a Word file as PDF" in word.json()["message"]


def test_preferences_save_config_roles_and_boards(
    tmp_path: Path, repo: Repo, clock: FakeClock
) -> None:
    client, path, config = setup(tmp_path, repo, clock)
    sent = fields(client.get("/setup").text, "/setup/preferences")
    skip = ("role", "other_roles", "year", "locations", "starter")
    sent = [(k, v) for k, v in sent if k not in skip]
    sent += [("role", "Backend Engineer"), ("role", "Data Engineer"), ("year", "2027"),
             ("other_roles", "Embedded Engineer"), ("locations", "Pune, Remote"),
             ("starter", "1")]  # fmt: skip
    out = client.post("/setup/preferences", content=urlencode(sent), headers=FORM,
                      follow_redirects=False)  # fmt: skip
    assert out.status_code == 303
    page = client.get(out.headers["location"]).text
    assert "Saved config.yaml (the old one is config.yaml.bak-" in page
    assert "Restart jobradar run to use them." in page
    cfg = load_config(config)
    assert cfg.filters.batch_years == [2026, 2027]
    assert cfg.filters.locations == ["Pune", "Remote"]
    assert len(cfg.sources.boards.companies) > 20 and cfg.sources.freehire.enabled
    [backup] = tmp_path.glob("config.yaml.bak-*")
    assert backup.read_text().startswith("# mine")
    roles = yaml.safe_load(path.read_text())["preferences"]["target_roles"]
    assert roles == ["Backend Engineer", "Data Engineer", "Embedded Engineer"]


def test_preferences_explain_a_bad_year(tmp_path: Path, repo: Repo, clock: FakeClock) -> None:
    client, _, config = setup(tmp_path, repo, clock)
    sent = [(k, v) for k, v in fields(client.get("/setup").text, "/setup/preferences")
            if k != "year"] + [("year", "twenty")]  # fmt: skip
    out = client.post("/setup/preferences", content=urlencode(sent), headers=FORM)
    assert "type your graduation year like 2026" in out.text
    assert config.read_text().startswith("# mine")  # untouched
