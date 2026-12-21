"""
quota_repo.py - the SQL behind the per-user quotas: one lock and one read of what a learner has used.

Why this file exists:
- A learner's usage is not stored in a counter that could drift; it is READ from the rows that already record the work: `roadmaps` (created today) and `jobs`
  (kind, status, and the `counts` the job saved when it finished: transcripts_fetched, credits_used, web_credits_used, youtube_searches). No new table or column.
- `lock_user` takes a per-user advisory lock that lives until the transaction ends. Two requests of the same learner arriving together then run
  "count, then insert the job" one after the other, so both cannot pass the check on the same free place. (Other learners are not slowed down.)
- A roadmap that FAILED and has no modules (the provider was overloaded before anything was built) is not counted as one of the day's roadmaps;
  the separate "generate jobs a day" count still bounds how often that can happen.
- "Today" is the UTC day (00:00 UTC = 05:30 IST). Every date and time is computed by Postgres from now(), never by the caller.
"""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Jobs whose `counts` carry transcript/credit numbers: the resolver (resolve_module), the gap filler (fill_gaps, regenerate_node) and the run graph
# (run_roadmap, which does both stages inside one job). The daily transcript cap used to look at resolve_module only.
# "generate" is in the list so that the market analyst's Tavily credits at creation are saved in the job's `web_credits_used` and must count toward the
# learner's daily web searches (a generate job has no transcripts, credits or YouTube searches, so adding it changes only the web number).
SPENDING_KINDS = ("generate", "resolve_module", "fill_gaps", "regenerate_node", "run_roadmap")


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


async def lock_user(session: AsyncSession, user_id: str) -> None:
    """Wait for any other admission of this learner that is in progress; the lock is released when this transaction commits or rolls back."""
    await session.execute(text("select pg_advisory_xact_lock(hashtextextended(:u, 0))"), {"u": user_id})


async def usage_of(session: AsyncSession, user_id: str, cycle_start: datetime, stuck_after_minutes: int) -> Usage:
    """Everything the quotas look at, in one round trip. `cycle_start` is the first moment (UTC) of the current Supadata billing cycle."""
    row = (await session.execute(
        text("""
            with d as (select date_trunc('day', now() at time zone 'utc') at time zone 'utc' as day_start),
                 j as (select kind, status, updated_at, created_at,
                              coalesce((counts->>'transcripts_fetched')::int, 0) as transcripts,
                              coalesce((counts->>'credits_used')::int, 0) as credits,
                              coalesce((counts->>'web_credits_used')::int, 0) as web,
                              coalesce((counts->>'youtube_searches')::int, 0) as searches
                       from jobs where user_id = cast(:u as uuid) and created_at >= least((select day_start from d), :cycle_start))
            select
              (select count(*) from roadmaps r, d where r.user_id = cast(:u as uuid) and r.created_at >= d.day_start
                                and not (r.status = 'failed' and not exists (select 1 from modules m where m.roadmap_id = r.id))),
              (select count(*) from j, d where j.created_at >= d.day_start and j.kind <> 'generate'),
              (select count(*) from jobs where user_id = cast(:u as uuid) and status in ('queued', 'running')
                                           and updated_at > now() - make_interval(mins => :stuck)),
              (select coalesce(sum(transcripts), 0) from j, d where j.created_at >= d.day_start and j.kind = any(:kinds)),
              (select coalesce(sum(web), 0)         from j, d where j.created_at >= d.day_start and j.kind = any(:kinds)),
              (select coalesce(sum(searches), 0)    from j, d where j.created_at >= d.day_start and j.kind = any(:kinds)),
              (select coalesce(sum(credits), 0)     from j where j.created_at >= :cycle_start and j.kind = any(:kinds)),
              (select count(*) from j, d where j.created_at >= d.day_start and j.kind = 'generate')
        """),
        {"u": user_id, "cycle_start": cycle_start, "stuck": stuck_after_minutes, "kinds": list(SPENDING_KINDS)})).one()
    return Usage(*(int(v) for v in row))


async def web_credits_today(session: AsyncSession, user_id: str) -> int:
    """Web-search credits this learner's jobs spent today (creation included): what is left of `web_searches_per_day` is the cap minus this."""
    row = await session.execute(
        text("""select coalesce(sum((counts->>'web_credits_used')::int), 0) from jobs
                where user_id = cast(:u as uuid) and kind = any(:kinds)
                  and created_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'"""),
        {"u": user_id, "kinds": list(SPENDING_KINDS)})
    return int(row.scalar())


async def transcripts_fetched_today(session: AsyncSession, user_id: str) -> int:
    """Transcripts this learner's jobs fetched today, over every kind of job that fetches them (the per-user daily cap)."""
    row = await session.execute(
        text("""select coalesce(sum((counts->>'transcripts_fetched')::int), 0) from jobs
                where user_id = cast(:u as uuid) and kind = any(:kinds)
                  and created_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'"""),
        {"u": user_id, "kinds": list(SPENDING_KINDS)})
    return int(row.scalar())
