"""
test_ledger.py - the quota ledger refuses to overspend, in memory and with a fake database.

Why: the 100 Supadata credits and the 10,000 daily YouTube units are shared and cannot be bought back.
"""
import asyncio

import pytest

from app.ingestion.ledger import BudgetExceeded, DbLedger, MemoryLedger, cap_for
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
    assert cap_for("supadata_credits", get_limits()) == (90, "total")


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
        if sql.startswith("select coalesce(sum"):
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
    assert "where service = :s and true" in store["sql"][1]                # 'total' period sums every day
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
