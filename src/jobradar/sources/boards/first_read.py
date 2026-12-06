"""What a board's first read brings in.

Before, a board's first read only recorded what was listed, so a new user saw no jobs until
companies posted new ones (often hours). Now a first read also passes on its newest postings
from the last week that pass the filters, quietly: they're matched and shown on the
dashboard, but never emailed (see `IncomingMessage.quiet`). Caps keep the AI work small on
the free Gemini quota: at most PER_BOARD a board, and PER_DAY across all first reads a day.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from jobradar.db.repo import Repo

WITHIN = timedelta(days=7)
PER_BOARD = 30
PER_DAY = 300


def allowance(repo: Repo, now: datetime, wanted: int) -> int:
    """How many of `wanted` first-read postings may come in today (and count them)."""
    key = f"first_read:{now.date().isoformat()}"
    used = int(repo.get_setting(key) or 0)
    take = max(min(wanted, PER_BOARD, PER_DAY - used), 0)
    if take:
        repo.set_setting(key, str(used + take))
    return take
