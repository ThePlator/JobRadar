"""What the release workflow needs from a tag: is it the version in pyproject.toml, is it a
pre-release, and the release notes from CHANGELOG.md.

    python scripts/release_info.py v1.0.0rc1 notes.md

Prints `version=…` and `prerelease=true|false` (for $GITHUB_OUTPUT) and writes the notes.
Exits 1 when the tag and pyproject.toml disagree, or a final release has no CHANGELOG section.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRE = re.compile(r"(a|b|rc|\.dev)\d+$")


class ReleaseError(Exception):
    pass


def section(changelog: str, heading: str) -> str | None:
    """The text under `## [heading]`, up to the next `## ` heading; None if it isn't there."""
    match = re.search(
        rf"^## \[{re.escape(heading)}\][^\n]*\n(.*?)(?=^## |\Z)", changelog, re.M | re.S
    )
    return match.group(1).strip() if match else None


def release_info(tag: str, pyproject: str, changelog: str) -> tuple[str, bool, str]:
    """(version, prerelease, notes) for `tag`. Raises ReleaseError."""
    version = tomllib.loads(pyproject)["project"]["version"]
    if tag != f"v{version}":
        raise ReleaseError(
            f"tag {tag} doesn't match version {version} in pyproject.toml; "
            f"set the version to {tag.removeprefix('v')} first, or tag v{version}"
        )
    prerelease = bool(PRE.search(version))
    notes = section(changelog, version)
    if notes is None and prerelease:
        notes = section(changelog, "Unreleased")
    if not notes:
        raise ReleaseError(f"CHANGELOG.md has no '## [{version}]' section to use as notes")
    return version, prerelease, notes


def main() -> None:
    tag, notes_path = sys.argv[1], Path(sys.argv[2])
    try:
        version, prerelease, notes = release_info(
            tag,
            (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
            (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"),
        )
    except ReleaseError as e:
        sys.exit(str(e))
    notes_path.write_text(notes + "\n", encoding="utf-8")
    print(f"version={version}")
    print(f"prerelease={str(prerelease).lower()}")


if __name__ == "__main__":
    main()
