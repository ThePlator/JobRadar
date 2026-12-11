"""Build one resume from the example profile, so the LaTeX engine has every package it needs.

Tectonic downloads LaTeX packages the first time a document uses them. The Docker image runs
this while it's built (`python -m jobradar.resume.warm`), so the first real resume compiles
without a download.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from jobradar.examples import example_file
from jobradar.profile import load_profile
from jobradar.resume.compile import CompileError, compile_pdf
from jobradar.resume.render import content_from_profile, render

TIMEOUT = 600  # the first run downloads the LaTeX packages


async def warm(template: str = "classic") -> Path:
    tex = render(content_from_profile(load_profile(example_file("profile.example.yaml"))), template)
    out = Path(tempfile.mkdtemp(prefix="jobradar-warm-")) / "example.pdf"
    return await compile_pdf(tex, out, time_limit=TIMEOUT)


def main() -> None:
    try:
        pdf = asyncio.run(warm())
    except CompileError as e:
        sys.exit(f"LaTeX warm-up failed: {e}")
    print(f"LaTeX ready: built {pdf}")


if __name__ == "__main__":
    main()
