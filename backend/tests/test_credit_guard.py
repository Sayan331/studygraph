"""
test_credit_guard.py - one roadmap may spend at most `supadata.credits_per_roadmap` credits over ALL its jobs.
"""
import asyncio

from app.ingestion.ledger import MemoryLedger
from app.limits import get_limits
from app.pipeline.credit_guard import make_credits_left


def run(coro):
    return asyncio.run(coro)


def test_credits_left_is_the_cap_minus_earlier_jobs_minus_what_this_job_spent_so_far():
    ledger = MemoryLedger()
    run(ledger.spend("supadata_credits", 20))                     # other roadmaps / earlier days in the cycle: not this roadmap's
    seen = {"earlier": 7}

    async def earlier():
        return seen["earlier"]

    left = make_credits_left(earlier, ledger, cap=12)
    assert run(left()) == 5                                       # 12 - 7 earlier credits of this roadmap
    run(ledger.spend("supadata_credits", 3))                      # this job buys 3 more
    assert run(left()) == 2
    run(ledger.spend("supadata_credits", 10 - 3 + 3))
    assert run(left()) == 0                                       # never negative


def test_the_cap_comes_from_the_limits_file_by_default():
    assert get_limits().supadata.credits_per_roadmap == 12


def test_the_earlier_total_is_read_once_per_job_not_on_every_call():
    ledger = MemoryLedger()
    calls = []

    async def earlier():
        calls.append(1)
        return 0

    left = make_credits_left(earlier, ledger, cap=12)
    run(left()), run(left()), run(left())
    assert len(calls) == 1
