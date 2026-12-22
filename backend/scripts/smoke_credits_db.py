"""
smoke_credits_db.py - live check of the transcript-credit SQL against the real database, rolled back at the end (no quota spent).

Why this file exists: tests/test_credit_recording.py proves the behaviour with in-memory job rows; this proves the real SQL follows the same rules:
  - a purchase is written on the job row (and per module) in the same transaction as the global ledger, and a refund takes it off again;
  - ending or failing a job cannot overwrite that figure, nor a video rating result saved while it ran;
  - the roadmap and learner totals read job rows of every status, including a job still "running" (what a killed process leaves behind);
  - the roadmap cap refuses the purchase and leaves the global ledger untouched;
  - the resolver reads the roadmap's modules (sizes, prepared, concepts without a video) correctly.
Everything runs inside ONE outer transaction that is rolled back; each step is a savepoint inside it. Row counts and the ledger total are
checked afterwards. While it runs (a few seconds) a real transcript purchase would wait for the ledger lock.
Run from backend/:  python -m scripts.smoke_credits_db     (exit code 1 if any check fails)
"""
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import quota_repo, repo
from app.db.session import engine
from app.ingestion.ledger import BudgetExceeded, DbLedger, buying_for
from app.pipeline.resolve_store import DbResolveStore
from app.schemas.profile import Intake

failures: list[str] = []


def check(label: str, ok: bool, seen=None) -> None:
    print(("PASS  " if ok else "FAIL  ") + label + ("" if ok or seen is None else f"  (got {seen})"))
    if not ok:
        failures.append(label)


async def totals(conn) -> tuple:
    out = []
    for query in ("select count(*) from auth.users", "select count(*) from roadmaps", "select count(*) from jobs",
                  "select coalesce(sum(amount), 0) from api_usage where service = 'supadata_credits'"):
        out.append(int((await conn.execute(text(query))).scalar()))
    return tuple(out)


async def main() -> None:
    async with engine.connect() as conn:
        before = await totals(conn)
        await conn.rollback()
        outer = await conn.begin()

        def factory() -> AsyncSession:
            return AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)

        async def write(fn, *args, **kwargs):
            async with factory() as s, s.begin():
                return await fn(s, *args, **kwargs)

        async def sql(query: str, **params):
            async with factory() as s, s.begin():
                result = await s.execute(text(query), params)
                return result.fetchall() if result.returns_rows else None

        async def counts_of(job) -> dict:
            value = (await sql("select counts from jobs where id = cast(:j as uuid)", j=str(job)))[0][0]
            return json.loads(value) if isinstance(value, str) else value

        async def ledger_total() -> int:
            return (await sql("select coalesce(sum(amount), 0) from api_usage where service = 'supadata_credits'"))[0][0]

        try:
            uid = str(uuid4())
            await sql("insert into auth.users (id, aud, role, email) values (cast(:u as uuid), 'authenticated', 'authenticated', :e)",
                      u=uid, e=f"credit-check-{uid[:8]}@invalid.example")
            rid, _ = await write(repo.create_roadmap_and_job, uid, Intake(topics=["credit smoke"]))
            modules = []
            for position, built in ((1, True), (2, False)):
                mid, cid = str(uuid4()), str(uuid4())
                modules.append(mid)
                await sql("insert into modules (id, roadmap_id, title, position) values (cast(:m as uuid), cast(:r as uuid), 't', :p)",
                          m=mid, r=str(rid), p=position)
                await sql("""insert into concepts (id, roadmap_id, module_id, slug, title, level, description, est_minutes)
                             values (cast(:c as uuid), cast(:r as uuid), cast(:m as uuid), :s, 't', 'core', 'd', 10)""",
                          c=cid, r=str(rid), m=mid, s=f"c{position}")
                await sql("""insert into path_steps (roadmap_id, position, concept_id, built_at, gap)
                             values (cast(:r as uuid), :p, cast(:c as uuid), :b, :g)""",
                          r=str(rid), p=position, c=cid, b=datetime.now(timezone.utc) if built else None, g=built)
            m1, m2 = modules

            job = await write(repo.create_resolve_job, rid, uid)
            await write(repo.update_job, job, status="running", stage="starting", counts={"credits_used": 0})
            ledger_before = await ledger_total()
            ledger = DbLedger(factory, job_id=job)
            with buying_for(m2):
                await ledger.spend("supadata_credits", 1)
                await ledger.spend("supadata_credits", 1)
                await ledger.refund("supadata_credits", 1)
                await ledger.spend("supadata_credits", 1)
            seen = await counts_of(job)
            check("purchases and the refund are on the job row, also per module", seen == {"credits_used": 2, f"credits_module:{m2}": 2}, seen)
            check("the global ledger rose by the same amount", await ledger_total() == ledger_before + 2)

            async with engine.connect() as other:          # a second database session, as a second job would be
                free = (await other.execute(text("select pg_try_advisory_xact_lock(hashtext('ledger:supadata_credits'))"))).scalar()
                await other.rollback()
            check("while one purchase is uncommitted, another session cannot start one (same lock)", free is False, free)

            check("a RUNNING job (what a killed process leaves) counts for the roadmap", (await write(quota_repo.roadmap_credits, str(rid)))[0] == 2)

            rating = {"result": "used", "seconds": 17.3, "asked": 2, "rated": 2, "videos": {"a": {"c1": 3}, "b": {}}}
            await write(repo.record_job_rating, job, m2, rating)
            seen = await counts_of(job)
            check("a rating result is added to the job row beside the credits",
                  seen == {"credits_used": 2, f"credits_module:{m2}": 2, f"rating_module:{m2}": rating}, seen)

            await write(repo.update_job, job, status="failed", error="x: y", counts={"llm_calls": 3, "credits_used": 99})
            seen = await counts_of(job)
            check("ending or failing the job keeps the recorded figure and the rating",
                  seen == {"llm_calls": 3, "credits_used": 2, f"credits_module:{m2}": 2, f"rating_module:{m2}": rating}, seen)

            retry = await write(repo.create_resolve_job, rid, uid)
            await write(repo.update_job, retry, status="running", counts={"credits_used": 0})
            seen = await write(quota_repo.roadmap_credits, str(rid), m2)
            check("a retry adds nothing until it buys: (roadmap, module) = (2, 2)", seen == (2, 2), seen)
            start = datetime.now(timezone.utc) - timedelta(days=10)
            seen = await write(quota_repo.recorded_credits, str(retry), start)
            check("roadmap, month and day totals include the failed job", seen == (2, 2, 2), seen)
            usage = await write(quota_repo.usage_of, uid, start, 20)
            check("the learner's quota numbers include the failed job", (usage.credits_this_cycle, usage.transcripts_today) == (2, 2),
                  (usage.credits_this_cycle, usage.transcripts_today))

            await write(repo.update_job, job, counts={})
            await sql("update jobs set counts = cast(:c as jsonb) where id = cast(:j as uuid)", j=str(job), c=json.dumps({"credits_used": 12}))
            ledger_before = await ledger_total()
            try:
                await DbLedger(factory, job_id=retry).spend("supadata_credits", 1)
                check("the roadmap cap refuses a 13th credit", False, "it was allowed")
            except BudgetExceeded as err:
                check("the roadmap cap refuses a 13th credit", err.service == "supadata_credits_for_this_roadmap", err.service)
            check("a refused purchase leaves the global ledger untouched", await ledger_total() == ledger_before)

            plans = await DbResolveStore(factory).load_plans(str(rid), uid)
            seen = [(p.module_id == m, p.size, p.prepared, len(p.without_video)) for p, m in zip(plans, modules)]
            check("modules are read in order with size, prepared and missing videos", seen == [(True, 1, True, 1), (True, 1, False, 1)], seen)
            check("another learner reads nothing of it", await DbResolveStore(factory).load_plans(str(rid), str(uuid4())) == [])
        finally:
            await outer.rollback()

        after = await totals(conn)
        check("everything was rolled back (users, roadmaps, jobs, credit ledger)", after == before, (before, after))
    await engine.dispose()
    print("\nall checks passed" if not failures else f"\n{len(failures)} check(s) FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
