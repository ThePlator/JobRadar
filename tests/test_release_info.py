import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "release_info", Path(__file__).parent.parent / "scripts" / "release_info.py"
)
assert spec and spec.loader
release_info = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_info)

CHANGELOG = """# Changelog

## [Unreleased]

### Changed
- Next thing.

## [1.0.0] - 2026-12-20

### Added
- Docker image.

## [0.9.0]
- Old.
"""


def pyproject(version: str) -> str:
    return f'[project]\nname = "jobradar-agent"\nversion = "{version}"\n'


def test_a_release_uses_its_own_section() -> None:
    version, pre, notes = release_info.release_info("v1.0.0", pyproject("1.0.0"), CHANGELOG)
    assert (version, pre) == ("1.0.0", False)
    assert notes == "### Added\n- Docker image."


@pytest.mark.parametrize("version", ["1.0.0rc1", "1.1.0a2", "1.1.0b1", "1.1.0.dev3"])
def test_a_pre_release_falls_back_to_unreleased(version: str) -> None:
    _, pre, notes = release_info.release_info(f"v{version}", pyproject(version), CHANGELOG)
    assert pre
    assert notes == "### Changed\n- Next thing."


def test_the_tag_must_match_pyproject() -> None:
    with pytest.raises(release_info.ReleaseError, match=r"set the version to 1\.0\.1"):
        release_info.release_info("v1.0.1", pyproject("1.0.0"), CHANGELOG)


def test_a_final_release_needs_its_section() -> None:
    with pytest.raises(release_info.ReleaseError, match=r"no '## \[1.2.0\]'"):
        release_info.release_info("v1.2.0", pyproject("1.2.0"), CHANGELOG)


def test_the_current_version_can_be_tagged() -> None:
    """pyproject.toml's version has release notes, so tagging it won't fail on the CHANGELOG."""
    root = Path(__file__).parent.parent
    pyproject = (root / "pyproject.toml").read_text()
    version = release_info.tomllib.loads(pyproject)["project"]["version"]
    _, _, notes = release_info.release_info(
        f"v{version}", pyproject, (root / "CHANGELOG.md").read_text()
    )
    assert notes
