from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from jobradar.db.repo import Repo
from jobradar.llm import LLM
from jobradar.profile import resume_problems
from jobradar.profile_import import (
    ImportFailed,
    import_resume,
    read_resume,
    split_basics,
    target_path,
    to_yaml,
)
from tests.conftest import FakeClock
from tests.fakes import FakeCompletion, llm_settings

RESUME = """PRIYA SHARMA
priya.sharma@example.com | +91 98765 43210 | github.com/priyasharma | https://www.linkedin.com/in/priya-s
Pune, India

Summary
Final-year electrical engineering student building backend services in Python and FastAPI.

Education
B.Tech, Electrical Engineering, Example Institute of Technology, Pune
Aug 2022 - Jun 2026, CGPA 8.1

Skills
Languages: Python, Java, SQL
Backend: FastAPI, PostgreSQL, Docker

Experience
Backend Intern, Example Labs, Bengaluru, Jan 2026 - Apr 2026
- Built a REST API in FastAPI and PostgreSQL used by 12 internal tools.
- Cut the slowest report query from 9 s to 1.2 s with composite indexes.

Projects
Split CLI (Python, SQLite), Jan 2024 - Mar 2024
- Built a command-line app that settles group expenses in the fewest payments.
"""

DRAFT: dict[str, Any] = {
    "headline": "Backend Engineer",
    "location": "Pune, India",
    "summary": "Final-year electrical engineering student building backend services in "
    "**Python** and **FastAPI**.",
    "education": [
        {
            "degree": "B.Tech",
            "branch": "Electrical Engineering",
            "school": "Example Institute of Technology",
            "location": "Pune",
            "years": "Aug 2022 - Jun 2026",
            "graduation_year": 2026,
            "cgpa": 8.1,
        }
    ],
    "skills": {
        "Languages": ["Python", "Java", "SQL", "Rust"],  # Rust isn't on the resume
        "backend": ["FastAPI", "PostgreSQL", "Docker"],
    },
    "experience": [
        {
            "title": "Backend Intern",
            "company": "Example Labs",
            "location": "Bengaluru",
            "dates": "Jan 2026 - Apr 2026",
            "bullets": [
                {
                    "text": "Built a **REST API** in **FastAPI** and PostgreSQL used by 12 "
                    "internal tools.",
                    "tags": ["Python", "REST API", "fastapi"],
                },
                {
                    "text": "Cut the slowest report query from 9 s to 1.2 s — with **composite "
                    "indexes**.",
                    "tags": ["sql"],
                },
                {  # invented: 40% and Kubernetes appear nowhere in the resume
                    "text": "Raised deploy speed by 40% with **Kubernetes**.",
                    "tags": ["devops"],
                },
            ],
        },
        {"title": "Lead", "company": "Made Up Corp", "bullets": []},
    ],
    "projects": [
        {
            "name": "Split CLI",
            "dates": "Jan 2024 - Mar 2024",
            "stack": "Python, SQLite, Redis",  # Redis isn't on the resume
            "context": "",
            "tags": ["python", "cli"],
            "bullets": [
                {
                    "text": "Built a **command-line app** that settles group expenses in the "
                    "fewest payments.",
                    "tags": ["python", "algorithms"],
                }
            ],
        }
    ],
}


def make_pdf(path: Path, lines: list[str]) -> Path:
    """A one-page text PDF (Helvetica), enough for pypdf to read back."""
    ops = ["BT /F1 10 Tf 12 TL 50 780 Td"]
    for line in lines:
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({safe}) Tj T*")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    path.write_bytes(out)
    return path


def make_llm(repo: Repo, clock: FakeClock, fake: FakeCompletion) -> LLM:
    return LLM(llm_settings(), repo, clock=clock, completion=fake)


def test_basics_are_found_and_removed_from_the_text() -> None:
    basics, redacted = split_basics(RESUME)
    assert basics.name == "Priya Sharma"
    assert basics.email == "priya.sharma@example.com"
    assert basics.phone == "+91 98765 43210"
    assert basics.links == {
        "github": "https://github.com/priyasharma",
        "linkedin": "https://www.linkedin.com/in/priya-s",
    }
    lowered = redacted.casefold()
    for secret in ("priya", "sharma", "example.com", "98765", "github.com", "linkedin"):
        assert secret not in lowered
    assert "Aug 2022 - Jun 2026" in redacted  # dates aren't mistaken for phone numbers
    assert "12 internal tools" in redacted


@pytest.mark.parametrize(
    ("top", "name"),
    [("Sameer\nBackend Engineer", "Sameer"), ("Resume\n\nAnita Rao", "Anita Rao")],
)
def test_a_one_word_name_or_a_title_line_first(top: str, name: str) -> None:
    basics, redacted = split_basics(f"{top}\nme@example.com\n")
    assert basics.name == name
    assert name.split()[0].casefold() not in redacted.casefold()


async def test_import_keeps_what_the_resume_says_and_drops_the_rest(
    repo: Repo, clock: FakeClock, tmp_path: Path
) -> None:
    fake = FakeCompletion(DRAFT)
    resume = tmp_path / "resume.txt"
    resume.write_text(RESUME)

    imported = await import_resume(resume, make_llm(repo, clock, fake), "gemini/x")

    sent = fake.calls[0]["messages"][0]["content"].casefold()
    for secret in ("priya", "sharma", "example.com", "98765", "github.com"):
        assert secret not in sent  # the provider never sees name, email, phone or links
    p = imported.profile
    assert p["basics"]["name"] == "Priya Sharma"
    assert p["basics"]["email"] == "priya.sharma@example.com"
    assert p["skills"] == {
        "languages": ["Python", "Java", "SQL"],
        "backend": ["FastAPI", "PostgreSQL", "Docker"],
    }
    assert p["education"][0]["cgpa"] == 8.1
    assert p["education"][0]["graduation_year"] == 2026
    [job] = p["experience"]  # "Made Up Corp" isn't on the resume
    assert job["id"] == "exp-example-labs"
    assert [b["id"] for b in job["bullets"]] == ["el-1", "el-2"]
    assert job["bullets"][1]["text"] == (
        "Cut the slowest report query from 9 s to 1.2 s, with **composite indexes**."
    )  # no em dashes
    assert job["bullets"][0]["tags"] == ["python", "rest-api", "fastapi"]
    [project] = p["projects"]
    assert project["stack"] == "Python, SQLite"
    assert project["bullets"][0]["id"] == "sc-1"
    dropped = "\n".join(imported.dropped)
    assert "skill 'Rust'" in dropped
    assert "40%" in dropped and "kubernetes" in dropped
    assert "Made Up Corp" in dropped
    assert imported.bullets == 3
    assert resume_problems(p) == []  # usable for resumes as is

    text = to_yaml(imported, resume, date(2026, 12, 6))
    assert text.startswith("# Imported from resume.txt on 2026-12-06")
    assert yaml.safe_load(text) == p


async def test_invented_cgpa_year_and_summary_are_dropped(
    repo: Repo, clock: FakeClock, tmp_path: Path
) -> None:
    draft = {
        "summary": "Engineer with 5 years of experience.",
        "education": [{"degree": "B.Tech", "graduation_year": 2027, "cgpa": 9.4}],
    }
    resume = tmp_path / "resume.md"
    resume.write_text(RESUME)
    imported = await import_resume(resume, make_llm(repo, clock, FakeCompletion(draft)), "gemini/x")
    assert "summary" not in imported.profile
    assert imported.profile["education"] == [{"degree": "B.Tech"}]
    assert len(imported.dropped) == 3


async def test_a_fresher_with_no_experience_imports(
    repo: Repo, clock: FakeClock, tmp_path: Path
) -> None:
    draft = {"projects": DRAFT["projects"], "skills": {"languages": ["Python"]}}
    resume = tmp_path / "resume.txt"
    resume.write_text(RESUME)
    imported = await import_resume(resume, make_llm(repo, clock, FakeCompletion(draft)), "gemini/x")
    assert "experience" not in imported.profile
    assert imported.bullets == 1
    assert resume_problems(imported.profile) == []


async def test_a_text_pdf_is_read(repo: Repo, clock: FakeClock, tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "resume.pdf", RESUME.splitlines())
    assert "12 internal tools" in read_resume(pdf)
    imported = await import_resume(pdf, make_llm(repo, clock, FakeCompletion(DRAFT)), "gemini/x")
    assert imported.profile["basics"]["email"] == "priya.sharma@example.com"


async def test_broken_answers_twice_give_a_clear_error(
    repo: Repo, clock: FakeClock, tmp_path: Path
) -> None:
    resume = tmp_path / "resume.txt"
    resume.write_text(RESUME)
    fake = FakeCompletion("not json", '{"skills": "nope"}')
    with pytest.raises(ImportFailed, match="Try again"):
        await import_resume(resume, make_llm(repo, clock, fake), "gemini/x")
    assert len(fake.calls) == 2  # one repair, then stop


def test_unreadable_files_say_what_to_do(tmp_path: Path) -> None:
    with pytest.raises(ImportFailed, match="not found"):
        read_resume(tmp_path / "nope.pdf")
    docx = tmp_path / "resume.docx"
    docx.write_bytes(b"PK")
    with pytest.raises(ImportFailed, match="save a Word file as PDF"):
        read_resume(docx)
    scanned = make_pdf(tmp_path / "scan.pdf", [])
    with pytest.raises(ImportFailed, match="scanned image"):
        read_resume(scanned)
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    with pytest.raises(ImportFailed):
        read_resume(broken)


def test_an_existing_profile_is_never_overwritten_without_force(tmp_path: Path) -> None:
    out = tmp_path / "profile.yaml"
    assert target_path(out, force=False) == out
    out.write_text("basics: {}")
    assert target_path(out, force=False) == tmp_path / "profile.imported.yaml"
    assert target_path(out, force=True) == out
