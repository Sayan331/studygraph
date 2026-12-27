"""
quota_repo.py - the SQL behind the per-user quotas: one lock and one read of what a learner has used.

Why this file exists:
- A learner's usage is not stored in a counter that could drift; it is READ from the rows that already record the work: `roadmaps` (created today) and `jobs`
  (kind, status, and the `counts` the job saved when it finished: transcripts_fetched, credits_used, web_credits_used, youtube_searches). No new table or column.
- `lock_user` takes a per-user advisory lock that lives until the transaction ends. Two requests of the same learner arriving together then run
  "count, then insert the job" one after the other, so both cannot pass the check on the same free place. (Other learners are not slowed down.)
- A roadmap that FAILED and has no modules (the provider was overloaded before anything was built) is not counted as one of the day's roadmaps;
  the separate "generate jobs a day" count still bounds how often that can happen.
- A curated roadmap (imported from a file by hand) is not counted either: nothing was generated for it. Nor is the row that holds a project.
- Reading a project and writing questions has its own daily count: it spends none of the shared paid quotas.
- "Today" is the UTC day (00:00 UTC = 05:30 IST). Every date and time is computed by Postgres from now(), never by the caller.
"""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Jobs whose `counts` carry transcript/credit numbers: the resolver (resolve_module), the gap filler (fill_gaps, regenerate_node) and the run graph
# (run_roadmap, which does both stages inside one job). The daily transcript cap used to look at resolve_module only.
# "build_stages" (a roadmap of several subjects) is in the list for the same reason as "generate": its market analysis searches the web.
# "generate" is in the list so that the market analyst's Tavily credits at creation are saved in the job's `web_credits_used` and must count toward the
# learner's daily web searches (a generate job has no transcripts, credits or YouTube searches, so adding it changes only the web number).
SPENDING_KINDS = ("generate", "build_stages", "resolve_module", "fill_gaps", "regenerate_node", "run_roadmap")
MODULE_CREDITS_PREFIX = "credits_module:"          # counts key: the credits a job bought for one module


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
    running_builds: int = 0              # of the running jobs, those planning later subjects


async def lock_user(session: AsyncSession, user_id: str) -> None:
    """Wait for any other admission of this learner that is in progress; the lock is released when this transaction commits or rolls back."""
    await session.execute(text("select pg_advisory_xact_lock(hashtextextended(:u, 0))"), {"u": user_id})


async def usage_of(session: AsyncSession, user_id: str, cycle_start: datetime, stuck_after_minutes: int) -> Usage:
    """Everything the quotas look at, in one round trip. `cycle_start` is the first moment (UTC) of the current Supadata billing cycle."""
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
    """Web-search credits this learner's jobs spent today (creation included): what is left of `web_searches_per_day` is the cap minus this."""
    row = await session.execute(
        text("""select coalesce(sum((counts->>'web_credits_used')::int), 0) from jobs
                where user_id = cast(:u as uuid) and kind = any(:kinds)
                  and created_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'"""),
        {"u": user_id, "kinds": list(SPENDING_KINDS)})
    return int(row.scalar())


async def record_job_credits(session: AsyncSession, job_id: str, amount: int, module_id: str | None) -> None:
    """Add `amount` transcript credits (negative = a refund) to one job's counts, and to the module they were bought for."""
    sets = "'credits_used', greatest(0, coalesce((counts->>'credits_used')::int, 0) + :n)"
    params: dict = {"j": job_id, "n": amount}
    if module_id:
        sets += ", cast(:k as text), greatest(0, coalesce((counts->>cast(:k as text))::int, 0) + :n)"
        params["k"] = f"{MODULE_CREDITS_PREFIX}{module_id}"
    await session.execute(text(f"update jobs set counts = counts || jsonb_build_object({sets}) where id = cast(:j as uuid)"), params)


async def subjects_of_job(session: AsyncSession, job_id: str) -> int:
    """How many subjects (stages) the roadmap of this job has: 0 for a roadmap that was not built from subjects."""
    row = await session.execute(
        text("select count(*) from roadmap_stages where roadmap_id = (select roadmap_id from jobs where id = cast(:j as uuid))"), {"j": job_id})
    return int(row.scalar() or 0)


async def subjects_of_roadmap(session: AsyncSession, roadmap_id: str) -> int:
    row = await session.execute(text("select count(*) from roadmap_stages where roadmap_id = cast(:r as uuid)"), {"r": roadmap_id})
    return int(row.scalar() or 0)


async def recorded_credits(session: AsyncSession, job_id: str, cycle_start: datetime) -> tuple[int, int, int]:
    """(this roadmap's credits, this learner's credits in the billing cycle, this learner's credits today) for the roadmap and learner of `job_id`,
    read from job rows whatever their status: a running, failed or interrupted job's purchases count like any other."""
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
    """(credits recorded on this roadmap's jobs, of which bought for `module_id`)."""
    row = (await session.execute(
        text("""select coalesce(sum((counts->>'credits_used')::int), 0), coalesce(sum((counts->>cast(:k as text))::int), 0)
                from jobs where roadmap_id = cast(:r as uuid) and kind = any(:kinds)"""),
        {"r": roadmap_id, "k": f"{MODULE_CREDITS_PREFIX}{module_id}", "kinds": list(SPENDING_KINDS)})).one()
    return int(row[0]), int(row[1])


async def transcripts_fetched_today(session: AsyncSession, user_id: str) -> int:
    """Transcripts this learner's jobs paid for or fetched today (the per-user daily cap). `credits_used` is written at the moment of purchase,
    `transcripts_fetched` only when a job ends, so the larger of the two is the truth for every job."""
    row = await session.execute(
        text("""select coalesce(sum(greatest(coalesce((counts->>'transcripts_fetched')::int, 0), coalesce((counts->>'credits_used')::int, 0))), 0) from jobs
                where user_id = cast(:u as uuid) and kind = any(:kinds)
                  and created_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'"""),
        {"u": user_id, "kinds": list(SPENDING_KINDS)})
    return int(row.scalar())
