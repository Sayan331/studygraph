"""
test_credit_recording.py - every transcript credit counts against the roadmap and learner limits, even when the job fails or is killed.

The real job runner and the real ingest and provider code run here. The job rows are a small in-memory stand-in that follows the two rules of the
database (app/db/quota_repo.record_job_credits and app/db/repo.update_job); scripts/smoke_credits_db.py proves the SQL itself does the same.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import date
from uuid import uuid4

import httpx
import pytest

from app.ingestion import ledger as ledger_module
from app.ingestion.ledger import BudgetExceeded, DbLedger, MemoryLedger, buying_for, check_purchase, current_module
from app.ingestion.transcripts import ProviderBusy, ProviderFailed, SupadataProvider
from app.limits import get_limits
from app.pipeline import resolve_runner

ROADMAP, USER = uuid4(), "u"


class JobRows:
    def __init__(self):
        self.counts: dict[str, dict] = {}
        self.roadmap: dict[str, str] = {}

    def total(self, roadmap) -> int:
        return sum(c.get("credits_used", 0) for j, c in self.counts.items() if self.roadmap[j] == str(roadmap))

    def record(self, job, amount):
        row = self.counts[job]
        row["credits_used"] = max(0, row.get("credits_used", 0) + amount)
        if current_module():
            key = f"credits_module:{current_module()}"
            row[key] = max(0, row.get(key, 0) + amount)

    def update(self, job, counts):
        kept = {k: v for k, v in self.counts[job].items() if k == "credits_used" or k.startswith("credits_module")}
        self.counts[job] = {**counts, **kept}


class JobLedger(MemoryLedger):
    """MemoryLedger plus what DbLedger adds for a job: the cap check and the record on the job row, in one step."""

    def __init__(self, rows: JobRows, job: str):
        super().__init__()
        self.rows, self.job = rows, job

    async def spend(self, service, amount):
        if service != "supadata_credits":
            return await super().spend(service, amount)
        check_purchase(amount=amount, roadmap=self.rows.total(self.rows.roadmap[self.job]), cycle=0, today=0, limits=get_limits())
        await super().spend(service, amount)
        self.rows.record(self.job, amount)

    async def refund(self, service, amount):
        await super().refund(service, amount)
        if service == "supadata_credits":
            self.rows.record(self.job, -amount)


def provider(ledger, status=200):
    def answer(request):
        return httpx.Response(status, json={"content": [{"text": "hi", "offset": 0, "duration": 1000}]})

    async def no_wait(_seconds):
        return None
    return SupadataProvider("key", ledger, http=httpx.AsyncClient(transport=httpx.MockTransport(answer)), sleep=no_wait)


@pytest.fixture
def world(monkeypatch):
    rows = JobRows()

    @asynccontextmanager
    async def factory():
        class Session:
            @asynccontextmanager
            async def begin(self):
                yield
        yield Session()

    async def update_job(_s, job_id, **kwargs):
        rows.roadmap.setdefault(str(job_id), str(ROADMAP))
        rows.counts.setdefault(str(job_id), {})
        if "counts" in kwargs:
            rows.update(str(job_id), kwargs["counts"])
        rows.status = kwargs.get("status", getattr(rows, "status", None))

    async def set_status(_s, *_):
        return None

    monkeypatch.setattr(resolve_runner.repo, "update_job", update_job)
    monkeypatch.setattr(resolve_runner.repo, "set_roadmap_status", set_status)

    def run(buys: int, then=None, fetch_status=200, **kw):
        """One resolve job that buys `buys` transcripts through the real provider, then does `then`. Returns the job id."""
        job = uuid4()

        async def fake_resolve(deps, **_):
            ledger = JobLedger(rows, str(job))
            source = provider(ledger, fetch_status)
            for i in range(buys):
                try:
                    with buying_for("module-1"):
                        await source.fetch(f"video{i}")
                except ProviderFailed:
                    pass
            if then is not None:
                await then()
            return {"concepts_mapped": 1, "credits_used": 99}           # a wrong end-of-job figure must not replace the recorded one

        monkeypatch.setattr(resolve_runner, "resolve_module", fake_resolve)
        asyncio.run(resolve_runner.run_resolve_job(job_id=job, roadmap_id=ROADMAP, user_id=USER, module_id=uuid4(), provider="gemini",
                                                   api_key="k", session_factory=factory, deps=object(), **kw))
        return str(job)

    rows.run = run
    return rows


def test_a_finished_job_records_exactly_what_it_bought(world):
    job = world.run(3)
    assert world.counts[job]["credits_used"] == 3 and world.counts[job]["credits_module:module-1"] == 3 and world.status == "done"


def test_a_job_that_fails_after_buying_keeps_its_credits(world):
    async def boom():
        raise RuntimeError("the judge broke")
    job = world.run(2, then=boom)
    assert world.status == "failed" and world.counts[job]["credits_used"] == 2 and world.total(ROADMAP) == 2


def test_a_job_that_hits_its_deadline_keeps_its_credits(world):
    async def slow():
        await asyncio.sleep(5)
    job = world.run(2, then=slow, deadline_seconds=0.5)
    assert world.status == "failed" and world.counts[job]["credits_used"] == 2


def test_a_killed_job_has_already_recorded_its_credits(world):
    class Killed(BaseException):              # like the process dying: no handler in the runner sees it, nothing more is written
        pass

    async def die():
        raise Killed

    with pytest.raises(Killed):
        world.run(2, then=die)
    assert world.status == "running" and world.total(ROADMAP) == 2


def test_resuming_after_a_failure_counts_each_purchase_once_and_stops_at_the_roadmap_cap(world):
    async def boom():
        raise RuntimeError("stop")
    world.run(7, then=boom)
    world.run(0)                                        # a retry that finds everything cached buys nothing and adds nothing
    assert world.total(ROADMAP) == 7
    job = None
    try:
        job = world.run(8)                              # tries to buy 8 more: only 5 are left of the 12
    finally:
        assert world.total(ROADMAP) == 12
    assert world.status == "failed" and world.counts[job]["credits_used"] == 5


def test_a_refused_or_refunded_request_records_nothing(world):
    job = world.run(3, fetch_status=500)                # Supadata says it did not charge
    assert world.counts[job]["credits_used"] == 0


@pytest.mark.parametrize("roadmap, cycle, today, service", [
    (12, 0, 0, "supadata_credits_for_this_roadmap"),
    (0, 30, 0, "supadata_credits_for_this_learner_this_month"),
    (0, 0, 10, "supadata_credits_for_this_learner_today"),
])
def test_each_cap_refuses_the_purchase_that_would_pass_it(roadmap, cycle, today, service):
    with pytest.raises(BudgetExceeded) as info:
        check_purchase(amount=1, roadmap=roadmap, cycle=cycle, today=today, limits=get_limits())
    assert info.value.service == service
    check_purchase(amount=1, roadmap=11, cycle=29, today=9, limits=get_limits())        # the last free place of each is allowed


# ---------------------------------------------------------------- the real DbLedger: one transaction, one lock

class FakeDb:
    """Just enough of Postgres for DbLedger: writes appear only when their transaction commits, and `pg_advisory_xact_lock` makes a second
    transaction wait until the first one ends. Every statement yields once, so two purchases really do run interleaved."""

    def __init__(self, recorded: int = 0):
        self.ledger, self.job_row, self.lock = 0, recorded, asyncio.Lock()
        self.fail_job_write = False

    def factory(self):
        db = self

        class Result:
            def __init__(self, value):
                self.value = value

            def scalar(self):
                return self.value

        class Session:
            def __init__(self):
                self.pending, self.locked = [], False

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            @asynccontextmanager
            async def begin(self):
                try:
                    yield
                    for apply in self.pending:                    # commit
                        apply()
                finally:                                          # an exception skips the commit: everything pending is lost
                    self.pending = []
                    if self.locked:
                        db.lock.release()

            async def execute(self, statement, params=None):
                sql = str(statement)
                await asyncio.sleep(0)
                if "pg_advisory_xact_lock" in sql:
                    await db.lock.acquire()
                    self.locked = True
                elif "current_date" in sql and sql.strip() == "select current_date":
                    return Result(date(2026, 12, 22))
                elif "sum(amount)" in sql:
                    return Result(db.ledger)
                elif sql.lstrip().startswith("insert into api_usage"):
                    self.pending.append(lambda n=params["n"]: setattr(db, "ledger", db.ledger + n))
                elif sql.lstrip().startswith("update api_usage"):
                    self.pending.append(lambda n=params["n"]: setattr(db, "ledger", max(0, db.ledger - n)))
                return Result(None)

        return Session()


@pytest.fixture
def real_ledger(monkeypatch):
    def make(db: FakeDb) -> DbLedger:
        async def recorded(session, job_id, cycle_start):
            await asyncio.sleep(0)
            return db.job_row, 0, 0

        async def record(session, job_id, amount, module_id):
            await asyncio.sleep(0)
            if db.fail_job_write:
                raise RuntimeError("the job row could not be written")
            session.pending.append(lambda: setattr(db, "job_row", db.job_row + amount))

        monkeypatch.setattr(ledger_module.quota_repo, "recorded_credits", recorded)
        monkeypatch.setattr(ledger_module.quota_repo, "record_job_credits", record)
        return DbLedger(db.factory, job_id=uuid4())
    return make


@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_failed_or_refunded_fetch_reverses_the_job_row_and_the_ledger_together(real_ledger, status):
    db = FakeDb()
    source = provider(real_ledger(db), status)
    with pytest.raises((ProviderFailed, ProviderBusy)):
        asyncio.run(source.fetch("video"))
    assert (db.ledger, db.job_row) == (0, 0)


def test_the_ledger_and_the_job_row_change_in_one_transaction_or_not_at_all(real_ledger):
    db = FakeDb()
    ledger = real_ledger(db)
    asyncio.run(ledger.spend("supadata_credits", 1))
    assert (db.ledger, db.job_row) == (1, 1)
    db.fail_job_write = True
    for change in (ledger.spend, ledger.refund):
        with pytest.raises(RuntimeError):
            asyncio.run(change("supadata_credits", 1))
        assert (db.ledger, db.job_row) == (1, 1)


def test_two_purchases_at_once_cannot_pass_the_roadmap_cap(real_ledger):
    db = FakeDb(recorded=11)
    ledger = real_ledger(db)

    async def both():
        return await asyncio.gather(ledger.spend("supadata_credits", 1), ledger.spend("supadata_credits", 1), return_exceptions=True)

    results = asyncio.run(both())
    assert [type(r) for r in results].count(BudgetExceeded) == 1 and results.count(None) == 1
    assert (db.job_row, db.ledger) == (12, 1)
