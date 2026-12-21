"""
test_ledger.py - the quota ledger refuses to overspend, in memory and with a fake database.

Why: the 100 Supadata credits and the 10,000 daily YouTube units are shared and cannot be bought back.
"""
import asyncio

import pytest

from datetime import date

from app.ingestion.ledger import BudgetExceeded, DbLedger, MemoryLedger, cap_for, cycle_start
from app.limits import get_limits


def run(coro):
    return asyncio.run(coro)


def test_spend_up_to_the_cap_then_refuse_without_spending():
    ledger = MemoryLedger()
    cap, _ = cap_for("supadata_credits", get_limits())
    run(ledger.spend("supadata_credits", cap - 1))
    run(ledger.spend("supadata_credits", 1))
    with pytest.raises(BudgetExceeded) as info:
        run(ledger.spend("supadata_credits", 1))
    assert run(ledger.used("supadata_credits")) == cap                     # the refused call spent nothing
    assert info.value.cap == cap and "used up" in str(info.value)


def test_a_request_that_would_cross_the_cap_is_refused_whole():
    ledger = MemoryLedger()
    run(ledger.spend("youtube_units", 7990))
    with pytest.raises(BudgetExceeded):
        run(ledger.spend("youtube_units", 100))                           # a search.list would pass 8,000
    run(ledger.spend("youtube_units", 10))


def test_refund_gives_units_back_but_never_below_zero():
    ledger = MemoryLedger()
    run(ledger.spend("supadata_credits", 5))
    run(ledger.refund("supadata_credits", 3))
    assert run(ledger.used("supadata_credits")) == 2
    run(ledger.refund("supadata_credits", 50))
    assert run(ledger.used("supadata_credits")) == 0


def test_services_are_counted_separately():
    ledger = MemoryLedger()
    run(ledger.spend("youtube_units", 8000))
    run(ledger.spend("supadata_credits", 1))


def test_period_comes_from_the_limits_file():
    assert cap_for("youtube_units", get_limits()) == (8000, "day")
    assert cap_for("supadata_credits", get_limits()) == (90, "cycle")                # 100 credits per monthly cycle, reset day 17


class FakeSession:
    """Plays a database: remembers the amount, answers the sum query, records the SQL text."""

    def __init__(self, store):
        self.store = store

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def begin(self):
        return self

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        self.store["sql"].append(sql)
        class R:
            def scalar(_):
                return self.store["amount"]
        if sql.startswith("select current_date"):
            class D:
                def scalar(_):
                    return self.store.get("today", date(2026, 12, 20))
            return D()
        if sql.startswith("select coalesce(sum"):
            self.store.setdefault("params", []).append(params)
            return R()
        if sql.startswith("insert into api_usage"):
            self.store["amount"] += params["n"]
        if sql.startswith("update api_usage"):
            self.store["amount"] = max(0, self.store["amount"] - params["n"])
        return R()


def test_db_ledger_locks_checks_then_writes_and_refuses_at_the_cap():
    store = {"amount": 88, "sql": []}
    ledger = DbLedger(lambda: FakeSession(store))
    run(ledger.spend("supadata_credits", 2))                               # 88 + 2 = 90 = cap
    assert store["amount"] == 90
    assert store["sql"][0].startswith("select pg_advisory_xact_lock")      # lock first, so two jobs cannot both pass
    assert "where service = :s and day >= :cycle_start" in store["sql"][2]   # the billing cycle, not every day ever
    assert store["params"][0]["cycle_start"] == date(2026, 12, 17)
    with pytest.raises(BudgetExceeded):
        run(ledger.spend("supadata_credits", 1))
    assert store["amount"] == 90
    run(ledger.refund("supadata_credits", 1))
    assert store["amount"] == 89


def test_zero_budget_mode_refuses_every_spend_and_every_provider_call(monkeypatch):
    import httpx
    from app.ingestion.transcripts import SupadataProvider
    from app.ingestion.youtube import YouTubeClient

    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "1")
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(200, json={})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    ledger = MemoryLedger()
    with pytest.raises(BudgetExceeded):
        run(ledger.spend("youtube_units", 1))
    with pytest.raises(BudgetExceeded):
        run(YouTubeClient("k", ledger, http).channel_by_handle("@x"))
    with pytest.raises(BudgetExceeded):
        run(SupadataProvider("k", ledger, http).fetch("abc"))
    assert sent == []                                              # nothing left the machine
    monkeypatch.delenv("STUDYGRAPH_ZERO_BUDGET")
    run(ledger.spend("youtube_units", 1))                          # and normal mode is unaffected


def test_supadata_only_zero_mode_blocks_credits_but_not_youtube_units(monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "supadata")
    ledger = MemoryLedger()
    run(ledger.spend("youtube_units", 5))                          # allowed
    with pytest.raises(BudgetExceeded):
        run(ledger.spend("supadata_credits", 1))


def test_search_services_have_their_own_caps_and_periods():
    lim = get_limits()
    assert cap_for("youtube_searches", lim) == (30, "day")
    assert cap_for("web_searches", lim) == (lim.web_search.monthly_cap, "month")
    ledger = MemoryLedger()
    run(ledger.spend("youtube_searches", 30))
    with pytest.raises(BudgetExceeded) as info:
        run(ledger.spend("youtube_searches", 1))
    assert info.value.service == "youtube_searches" and run(ledger.used("web_searches")) == 0


def test_zero_budget_also_refuses_searches(monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "1")
    for service in ("youtube_searches", "web_searches"):
        with pytest.raises(BudgetExceeded):
            run(MemoryLedger().spend(service, 1))


# ---------------------------------------------------------------- Supadata billing cycle (100 credits per cycle, reset day 17)

@pytest.mark.parametrize("today,start", [
    (date(2026, 12, 20), date(2026, 12, 17)),     # after the reset day: this month's 17th
    (date(2026, 12, 17), date(2026, 12, 17)),     # the reset day itself starts the new cycle
    (date(2027, 1, 16), date(2026, 12, 17)),      # the day before the reset: still the old cycle (next reset 17 Jan 2027)
    (date(2027, 1, 17), date(2027, 1, 17)),
    (date(2027, 1, 1), date(2026, 12, 17)),       # across the year boundary
    (date(2027, 3, 5), date(2027, 2, 17)),
])
def test_the_cycle_starts_on_the_reset_day(today, start):
    assert cycle_start(today, 17) == start


def test_the_boundary_uses_the_cycle_start_so_old_credits_stop_counting_and_current_ones_still_count():
    store = {"amount": 11, "sql": [], "today": date(2027, 1, 16)}
    ledger = DbLedger(lambda: FakeSession(store))
    run(ledger.used("supadata_credits"))
    assert store["params"][-1]["cycle_start"] == date(2026, 12, 17)               # 19-20 Dec credits still count on 16 Jan
    store["today"] = date(2027, 1, 17)
    run(ledger.used("supadata_credits"))
    assert store["params"][-1]["cycle_start"] == date(2027, 1, 17)                # on 17 Jan they no longer do (the filter moves, no row is changed)
    assert not any(s.startswith(("update api_usage", "delete")) for s in store["sql"])


def test_memory_ledger_and_zero_budget_still_work_with_the_cycle_period(monkeypatch):
    run(MemoryLedger().spend("supadata_credits", 90))
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "supadata")
    assert cap_for("supadata_credits", get_limits()) == (0, "total")


# ---------------------------------------------------------------- CountingLedger

def test_counting_ledger_counts_only_what_its_owner_spent_net_of_refunds():
    import asyncio
    from app.ingestion.ledger import CountingLedger, MemoryLedger
    shared = MemoryLedger()
    mine = CountingLedger(shared)

    async def go():
        await shared.spend("web_searches", 5)                       # somebody else
        await mine.spend("web_searches", 2)
        await mine.spend("web_searches", 1)
        await mine.refund("web_searches", 1)                        # the provider said it did not charge
        await mine.refund("web_searches", 9)                        # never below zero
        await mine.spend("web_searches", 1)
        await mine.used("web_searches")                              # reading passes through
    asyncio.run(go())
    assert mine.net("web_searches") == 1
    assert mine.net("supadata_credits") == 0


def test_counting_ledger_does_not_count_a_refused_spend_and_passes_the_error_on():
    import asyncio
    import pytest
    from app.ingestion.ledger import BudgetExceeded, CountingLedger, MemoryLedger
    cap = MemoryLedger().limits.web_search.monthly_cap
    mine = CountingLedger(MemoryLedger())

    async def go():
        await mine.spend("web_searches", cap)
        with pytest.raises(BudgetExceeded):
            await mine.spend("web_searches", 1)
    asyncio.run(go())
    assert mine.net("web_searches") == cap


def test_counting_ledger_caps_stop_a_spend_before_the_inner_ledger_sees_it():
    import asyncio
    import pytest
    from app.ingestion.ledger import BudgetExceeded, CountingLedger, MemoryLedger
    inner = MemoryLedger()
    mine = CountingLedger(inner, caps={"web_searches": 3})

    async def go():
        await mine.spend("web_searches", 2)
        with pytest.raises(BudgetExceeded) as err:
            await mine.spend("web_searches", 2)                         # 2 + 2 > 3: refused whole
        assert err.value.cap == 3
        await mine.spend("web_searches", 1)                              # exactly the allowance is fine
        await mine.spend("supadata_credits", 1)                          # services without a cap are not limited
    asyncio.run(go())
    assert mine.net("web_searches") == 3 and inner.amounts["web_searches"] == 3
