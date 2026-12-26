"""
smoke_quota_db.py - live check of the per-user quota SQL (app/db/quota_repo.py) against the real database, rolled back at the end (no quota spent).

Why this file exists: tests/test_quota.py proves the RULES with plain numbers; this proves the SQL that produces the numbers reads the real tables right:
  - the per-user daily transcript cap must count transcripts fetched by EVERY kind of job (resolve, fill gaps, run), not only `resolve_module`;
  - roadmaps and jobs made today are counted, yesterday's are not, and a learner only ever sees their OWN numbers;
  - a job that has shown no sign of life for `stuck_after_minutes` does not count as "running" (a crash must not lock a learner out);
  - credits are summed from the start of the billing cycle, the other numbers from the start of the UTC day.
  - a FAILED roadmap with no modules is not one of the day's roadmaps (one that kept modules still is); generate jobs started today are counted
    (retries included, yesterday's not); a generate job's `web_credits_used` is part of the day's web searches.
  - an imported (curated) roadmap is not one of the day's roadmaps.
A throw-away learner (a row in auth.users) and their rows are created inside one transaction and rolled back; we re-check the row counts afterwards.
Run from backend/:  python -m scripts.smoke_quota_db     (exit code 1 if any check fails)
"""
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import text

from app.db import quota_repo, repo
from app.db.session import SessionLocal, engine
from app.schemas.profile import Intake

failures: list[str] = []


def check(label: str, ok: bool) -> None:
    print(("PASS  " if ok else "FAIL  ") + label)
    if not ok:
        failures.append(label)


async def add_user(session) -> str:
    uid = str(uuid4())
    await session.execute(text("insert into auth.users (id, aud, role, email) values (cast(:u as uuid), 'authenticated', 'authenticated', :e)"),
                          {"u": uid, "e": f"quota-check-{uid[:8]}@invalid.example"})
    return uid


async def add_job(session, roadmap_id, uid, kind, status="done", counts=None, days_ago=0, minutes_idle=0):
    job_id = uuid4()
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    await session.execute(
        text("""insert into jobs (id, roadmap_id, user_id, kind, status, counts, created_at, updated_at)
                values (cast(:id as uuid), cast(:r as uuid), cast(:u as uuid), :k, :s, cast(:c as jsonb), :t, :t2)"""),
        {"id": str(job_id), "r": str(roadmap_id), "u": uid, "k": kind, "s": status, "c": json.dumps(counts or {}),
         "t": when, "t2": datetime.now(timezone.utc) - timedelta(minutes=minutes_idle)})
    return job_id


async def add_failed_roadmap(session, uid, with_module: bool):
    """A roadmap whose generate job failed (provider overloaded). With a module = partial work was kept."""
    rid, job_id = await repo.create_roadmap_and_job(session, uid, Intake(topics=["failed smoke"]))
    await session.execute(text("update jobs set status = 'failed', counts = cast(:c as jsonb) where id = cast(:j as uuid)"),
                          {"j": str(job_id), "c": json.dumps({"web_credits_used": 2})})
    await session.execute(text("update roadmaps set status = 'failed' where id = cast(:r as uuid)"), {"r": str(rid)})
    if with_module:
        await session.execute(text("insert into modules (roadmap_id, title, position) values (cast(:r as uuid), 'kept', 1)"), {"r": str(rid)})
    return rid


async def totals(session) -> tuple[int, int, int]:
    out = []
    for table in ("auth.users", "roadmaps", "jobs"):
        out.append(int((await session.execute(text(f"select count(*) from {table}"))).scalar()))
    return tuple(out)


async def main() -> None:
    cycle_start = datetime.now(timezone.utc) - timedelta(days=10)
    async with SessionLocal() as session:
        before = await totals(session)
        alice, bob = await add_user(session), await add_user(session)
        roadmap_id, _ = await repo.create_roadmap_and_job(session, alice, Intake(topics=["quota smoke"]))
        await add_job(session, roadmap_id, alice, "resolve_module", counts={"transcripts_fetched": 2, "credits_used": 2})
        await add_job(session, roadmap_id, alice, "run_roadmap", counts={"transcripts_fetched": 5, "credits_used": 5, "web_credits_used": 4, "youtube_searches": 1})
        await add_job(session, roadmap_id, alice, "fill_gaps", counts={"transcripts_fetched": 1, "credits_used": 1, "web_credits_used": 3, "youtube_searches": 2})
        await add_job(session, roadmap_id, alice, "build_path", counts={})
        await add_job(session, roadmap_id, alice, "resolve_module", counts={"transcripts_fetched": 9, "credits_used": 9}, days_ago=2)     # an old one: this cycle, not today
        await add_job(session, roadmap_id, alice, "run_roadmap", status="running", minutes_idle=1)                                          # alive
        await add_job(session, roadmap_id, alice, "fill_gaps", status="running", minutes_idle=60)                                           # silent for an hour: stuck
        await add_job(session, roadmap_id, bob, "resolve_module", counts={"transcripts_fetched": 4})                                        # someone else's
        await add_failed_roadmap(session, alice, with_module=False)                                                                         # not counted as a roadmap
        await add_failed_roadmap(session, alice, with_module=True)                                                                          # partial work kept: counted
        await add_job(session, roadmap_id, alice, "generate", status="done", counts={"web_credits_used": 3})                                 # a retry that finished
        await add_job(session, roadmap_id, alice, "generate", status="failed", counts={"web_credits_used": 5}, days_ago=2)                   # yesterday's: not today
        await add_job(session, roadmap_id, bob, "generate", status="done", counts={"web_credits_used": 6})                                   # someone else's

        await session.execute(text("""insert into roadmaps (user_id, title, topics, status, origin)
                                      values (cast(:u as uuid), 'imported', cast(:t as text[]), 'ready', 'curated')"""), {"u": alice, "t": ["x"]})

        print("--- the daily transcript cap")
        old = (await session.execute(text("""select coalesce(sum((counts->>'transcripts_fetched')::int), 0) from jobs
                where user_id = cast(:u as uuid) and kind = 'resolve_module' and created_at >= date_trunc('day', now())"""), {"u": alice})).scalar()
        print(f"      (the OLD query, resolve_module only, says alice fetched {old} today)")
        new = await quota_repo.transcripts_fetched_today(session, alice)
        check(f"every kind of job counts: 2 + 5 + 1 = 8 (not just resolve's {old}); yesterday's 9 and bob's 4 do not (got {new})", new == 8)
        check("repo.transcripts_fetched_today (the one the resolver calls) agrees", await repo.transcripts_fetched_today(session, alice) == 8)

        print("--- the usage numbers")
        u = await quota_repo.usage_of(session, alice, cycle_start, 20)
        check(f"alice: 2 roadmaps today = the live one + the failed one that kept a module; the failed EMPTY one and the imported one are free (got {u.roadmaps_today})", u.roadmaps_today == 2)
        check(f"alice: 4 generate jobs today = 3 first attempts + 1 retry; yesterday's and bob's do not count (got {u.generates_today})", u.generates_today == 4)
        check(f"alice: 6 jobs today, not counting her roadmap's generate job and yesterday's (got {u.jobs_today})", u.jobs_today == 6)
        check(f"alice: 2 running jobs = her new roadmap's queued generate job + the live run; the one silent for an hour is stuck, not running (got {u.running_jobs})", u.running_jobs == 2)
        check(f"alice: transcripts today 8, web searches 7 + 2 + 2 + 3 from the generate jobs = 14, youtube searches 3 (got {u.transcripts_today}, {u.web_searches_today}, {u.youtube_searches_today})",
              (u.transcripts_today, u.web_searches_today, u.youtube_searches_today) == (8, 14, 3))
        check(f"quota_repo.web_credits_today (what the generate job reads to know what is left) agrees with usage_of: 14 (got {await quota_repo.web_credits_today(session, alice)})",
              await quota_repo.web_credits_today(session, alice) == 14)
        check(f"alice: credits this cycle 2+5+1+9 = 17 (got {u.credits_this_cycle})", u.credits_this_cycle == 17)
        b = await quota_repo.usage_of(session, bob, cycle_start, 20)
        check(f"bob sees only his own: 0 roadmaps, 1 job, 4 transcripts (got {b.roadmaps_today}, {b.jobs_today}, {b.transcripts_today})", (b.roadmaps_today, b.jobs_today, b.transcripts_today) == (0, 1, 4))
        nobody = await quota_repo.usage_of(session, str(uuid4()), cycle_start, 20)
        check("a user with no rows has all zeros", nobody == quota_repo.Usage())

        await quota_repo.lock_user(session, alice)
        check("the per-user advisory lock can be taken", True)
        await session.rollback()
        after = await totals(session)
        check(f"rolled back: users/roadmaps/jobs unchanged {before} -> {after}", before == after)
    await engine.dispose()
    if failures:
        print(f"\n{len(failures)} check(s) FAILED")
        sys.exit(1)
    print("\nall checks passed")


asyncio.run(main())
