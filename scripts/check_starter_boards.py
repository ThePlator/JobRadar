"""Read every starter board live and report the ones that fail; run before a release.

    uv run python scripts/check_starter_boards.py

Exits 1 when any board is gone or can't be read, so starter.yaml can be fixed first. It only
reads the boards' public job lists (the same calls `jobradar run` makes), one at a time.
"""

from __future__ import annotations

import asyncio
import sys

import httpx

from jobradar.config import BoardRef
from jobradar.sources.boards import starter
from jobradar.sources.boards.base import BoardGone, BoardUnavailable
from jobradar.sources.boards.readers import READERS
from jobradar.sources.boards.watcher import USER_AGENT


async def main() -> int:
    failed = 0
    async with httpx.AsyncClient(
        timeout=30, follow_redirects=False, headers={"User-Agent": USER_AGENT}
    ) as client:
        for b in starter.load():
            ref = BoardRef.model_validate({"ats": b.ats, "company": b.board, "name": b.name})
            try:
                postings = await READERS[ref.ats](client, ref.company)
            except BoardGone:
                failed += 1
                print(f"✗ {b.name} ({b.ats}): gone (404)")
                continue
            except BoardUnavailable as e:
                failed += 1
                print(f"✗ {b.name} ({b.ats}): {e}")
                continue
            print(f"✓ {b.name} ({b.ats}): {len(postings)} postings")
            await asyncio.sleep(1)  # be gentle: these are other companies' servers
    print(f"\n{len(starter.load()) - failed} ok, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
