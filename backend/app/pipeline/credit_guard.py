"""
credit_guard.py - how many Supadata credits ONE roadmap may still spend.

Why this file exists: the shared transcript library makes later modules cheaper, but a roadmap must still have a ceiling so one run cannot
eat the monthly cycle. `supadata.credits_per_roadmap` (limits.yaml) counts credits over all the roadmap's jobs together:
  earlier = credits recorded in this roadmap's finished jobs (job rows, read once per job)
  spent now = the ledger's rise since this job started
  left = cap - earlier - spent now (never below 0)
The resolver and the gap filler take `min(their own per-run limit, left)`. A job killed before it wrote its counts loses its figure
(it would have been counted otherwise); the global ledger and the monthly cap still hold in that case.
"""
from collections.abc import Awaitable, Callable

from app.ingestion.ledger import Ledger
from app.limits import get_limits

CreditsLeft = Callable[[], Awaitable[int]]


def make_credits_left(earlier: Callable[[], Awaitable[int]], ledger: Ledger, cap: int | None = None) -> CreditsLeft:
    cap = get_limits().supadata.credits_per_roadmap if cap is None else cap
    state: dict[str, int] = {}

    async def left() -> int:
        if not state:
            state["earlier"] = await earlier()
            state["start"] = await ledger.used("supadata_credits")
        spent_now = await ledger.used("supadata_credits") - state["start"]
        return max(0, cap - state["earlier"] - spent_now)

    return left
