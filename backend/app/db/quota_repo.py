"""Database operations for quota repo."""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Count job types that consume shared credits or searches.
SPENDING_KINDS = ("generate", "build_stages", "resolve_module", "fill_gaps", "regenerate_node", "run_roadmap")
MODULE_CREDITS_PREFIX = "credits_module:"


@dataclass(frozen=True)
class Usage:
    roadmaps_today: int = 0
    jobs_today: int = 0
    running_jobs: int = 0
    transcripts_today: int = 0
    web_searches_today: int = 0
    youtube_searches_today: int = 0
    credits_this_cycle: int = 0
    generates_today: int = 0
    question_jobs_today: int = 0
    running_builds: int = 0


async def lock_user(session: AsyncSession, user_id: str) -> None:
    await session.execute(text("select pg_advisory_xact_lock(hashtextextended(:u, 0))"), {"u": user_id})


async def usage_of(session: AsyncSession, user_id: str, cycle_start: datetime, stuck_after_minutes: int) -> Usage:
    row = (await session.execute(
        text("""
            with d as (select date_trunc('day', now() at time zone 'utc') at time zone 'utc' as day_start),
                 j as (select kind, status, updated_at, created_at,
                              greatest(coalesce((counts->>'transcripts_fetched')::int, 0), coalesce((counts->>'credits_used')::int, 0)) as transcripts,
                              coalesce((counts->>'credits_used')::int, 0) as credits,
                              coalesce((counts->>'web_credits_used')::int, 0) as web,
                              coalesce((counts->>'youtube_searches')::int, 0) as searches
                       from jobs where user_id = cast(:u as uuid) and created_at >= least((select day_start from d), :cycle_start))
            select
              (select count(*) from roadmaps r, d where r.user_id = cast(:u as uuid) and r.created_at >= d.day_start
                                and r.origin = 'generated'
                                and not (r.status = 'failed' and not exists (select 1 from modules m where m.roadmap_id = r.id))),
              (select count(*) from j, d where j.created_at >= d.day_start and j.kind not in ('generate', 'project_questions', 'write_notes')),
              (select count(*) from jobs where user_id = cast(:u as uuid) and status in ('queued', 'running')
                                           and updated_at > now() - make_interval(mins => :stuck)),
              (select coalesce(sum(transcripts), 0) from j, d where j.created_at >= d.day_start and j.kind = any(:kinds)),
              (select coalesce(sum(web), 0)         from j, d where j.created_at >= d.day_start and j.kind = any(:kinds)),
              (select coalesce(sum(searches), 0)    from j, d where j.created_at >= d.day_start and j.kind = any(:kinds)),
              (select coalesce(sum(credits), 0)     from j where j.created_at >= :cycle_start and j.kind = any(:kinds)),
              (select count(*) from j, d where j.created_at >= d.day_start and j.kind = 'generate'),
              (select count(*) from j, d where j.created_at >= d.day_start and j.kind in ('project_questions', 'write_notes')),
              (select count(*) from jobs where user_id = cast(:u as uuid) and status in ('queued', 'running') and kind = 'build_stages'
                                           and updated_at > now() - make_interval(mins => :stuck))
        """),
        {"u": user_id, "cycle_start": cycle_start, "stuck": stuck_after_minutes, "kinds": list(SPENDING_KINDS)})).one()
    return Usage(*(int(v) for v in row))


async def web_credits_today(session: AsyncSession, user_id: str) -> int:
    row = await session.execute(
        text("""select coalesce(sum((counts->>'web_credits_used')::int), 0) from jobs
                where user_id = cast(:u as uuid) and kind = any(:kinds)
                  and created_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'"""),
        {"u": user_id, "kinds": list(SPENDING_KINDS)})
    return int(row.scalar())


async def record_job_credits(session: AsyncSession, job_id: str, amount: int, module_id: str | None) -> None:
    sets = "'credits_used', greatest(0, coalesce((counts->>'credits_used')::int, 0) + :n)"
    params: dict = {"j": job_id, "n": amount}
    if module_id:
        sets += ", cast(:k as text), greatest(0, coalesce((counts->>cast(:k as text))::int, 0) + :n)"
        params["k"] = f"{MODULE_CREDITS_PREFIX}{module_id}"
    await session.execute(text(f"update jobs set counts = counts || jsonb_build_object({sets}) where id = cast(:j as uuid)"), params)


async def recorded_credits(session: AsyncSession, job_id: str, cycle_start: datetime) -> tuple[int, int, int]:
    row = (await session.execute(
        text("""
            with me as (select roadmap_id, user_id from jobs where id = cast(:j as uuid)),
                 d as (select date_trunc('day', now() at time zone 'utc') at time zone 'utc' as day_start)
            select
              (select coalesce(sum((j.counts->>'credits_used')::int), 0) from jobs j, me where j.roadmap_id = me.roadmap_id and j.kind = any(:kinds)),
              (select coalesce(sum((j.counts->>'credits_used')::int), 0) from jobs j, me
                 where j.user_id = me.user_id and j.kind = any(:kinds) and j.created_at >= :cycle_start),
              (select coalesce(sum((j.counts->>'credits_used')::int), 0) from jobs j, me, d
                 where j.user_id = me.user_id and j.kind = any(:kinds) and j.created_at >= d.day_start)
        """), {"j": job_id, "cycle_start": cycle_start, "kinds": list(SPENDING_KINDS)})).one()
    return int(row[0]), int(row[1]), int(row[2])


async def roadmap_credits(session: AsyncSession, roadmap_id: str, module_id: str | None = None) -> tuple[int, int]:
    row = (await session.execute(
        text("""select coalesce(sum((counts->>'credits_used')::int), 0), coalesce(sum((counts->>cast(:k as text))::int), 0)
                from jobs where roadmap_id = cast(:r as uuid) and kind = any(:kinds)"""),
        {"r": roadmap_id, "k": f"{MODULE_CREDITS_PREFIX}{module_id}", "kinds": list(SPENDING_KINDS)})).one()
    return int(row[0]), int(row[1])


async def transcripts_fetched_today(session: AsyncSession, user_id: str) -> int:
    row = await session.execute(
        text("""select coalesce(sum(greatest(coalesce((counts->>'transcripts_fetched')::int, 0), coalesce((counts->>'credits_used')::int, 0))), 0) from jobs
                where user_id = cast(:u as uuid) and kind = any(:kinds)
                  and created_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'"""),
        {"u": user_id, "kinds": list(SPENDING_KINDS)})
    return int(row.scalar())
