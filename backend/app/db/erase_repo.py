"""
erase_repo.py - what a learner has stored, and deleting it: one roadmap's content, or everything (deleting needs migration 014).

Why this file exists:
- Rows of `roadmaps` and `jobs` are never deleted, because the daily limits are counted from them. Deleting therefore EMPTIES those two (dates and
  counts stay, words go) and removes the roadmap's rows from every other table.
- Every table of the database is listed below with what deleting does to it. A test fails when a migration adds a table that is not listed.
- The public sample and curated (imported) roadmaps are never touched, not even for their owner. The database refuses it as well.
- A roadmap whose content was deleted has an empty title; the database keeps that in step with `erased_at`. Code that reads roadmaps leaves such rows
  out with `title <> ''`, which also works before the migration has run.

No function here commits: the caller puts the whole delete in ONE transaction, so it happens completely or not at all.
"""
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.segment_judge import title_key
from app.db import project_repo, quota_repo, repo

# The roadmap's rows are removed from these, in this order (rows that point at others first).
ROADMAP_TABLES = ("project_questions", "projects", "progress", "concept_candidates", "path_steps", "concept_edges", "concepts", "modules",
                  "roadmap_stages", "learner_profiles", "roadmap_versions")
EMPTIED_TABLES = ("roadmaps", "jobs")                         # rows stay with their dates and counts
NAMED_CACHE_TABLES = ("market_snapshots", "segment_judgements")    # shared: removed only when no other roadmap uses the same topics or concept name
PERSON_TABLES = ("profiles",)                                 # the learner's own settings: "delete everything" only
KEPT_TABLES = ("resources", "transcript_chunks", "channels", "field_maps", "api_usage", "usage_counters")    # public material and counters

NOT_READY = "Deleting is not switched on yet on this server."
NOT_FOUND = "Roadmap not found."
PROTECTED = "A public or curated roadmap cannot be deleted here."
BUSY = "A job is still running. Wait for it to finish, then delete."

IDS = "any(cast(:ids as uuid[]))"


class Refused(Exception):
    """Nothing was changed; `status` is the HTTP answer and the message says why."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


async def is_ready(session: AsyncSession) -> bool:
    """False until migration 014 has run."""
    return bool((await session.execute(text("select to_regclass('roadmap_stages') is not null"))).scalar())


# ---------------------------------------------------------------- what is stored

async def stored(session: AsyncSession, user_id: str) -> tuple[list[dict], int, int]:
    """(one row per roadmap of this learner that still has content, their ticks on other people's roadmaps, how many roadmaps were deleted)."""
    u = {"u": user_id}
    rows = (await session.execute(
        text("""select r.id, r.title, r.created_at, r.is_sample, r.origin = 'curated' as curated, r.origin = 'project' as is_project,
                       (select count(*) from modules m where m.roadmap_id = r.id) as modules,
                       (select count(*) from concepts c where c.roadmap_id = r.id) as concepts,
                       (select count(*) from progress g where g.roadmap_id = r.id and g.user_id = cast(:u as uuid) and g.status = 'done'
                                                          and g.segment_ref = '') as ticks,
                       (select count(*) from jobs j where j.roadmap_id = r.id) as jobs,
                       exists (select 1 from learner_profiles p where p.roadmap_id = r.id) as study_profile,
                       exists (select 1 from path_steps s where s.roadmap_id = r.id
                               and (jsonb_array_length(s.segments) > 0 or jsonb_array_length(s.chosen_segments) > 0)) as resources
                from roadmaps r where r.user_id = cast(:u as uuid) and r.title <> '' order by r.created_at desc"""), u)).mappings().all()
    other_ticks = (await session.execute(
        text("""select count(*) from progress g join roadmaps r on r.id = g.roadmap_id
                where g.user_id = cast(:u as uuid) and g.status = 'done' and g.segment_ref = '' and r.user_id <> cast(:u as uuid)"""), u)).scalar()
    deleted = (await session.execute(text("select count(*) from roadmaps where user_id = cast(:u as uuid) and title = ''"), u)).scalar()
    projects, forms = [], set()
    if await is_ready(session):                                                    # this table and this column exist only after 014
        projects = await project_repo.listing(session, user_id)
        forms = set((await session.execute(
            text("select id from roadmaps where user_id = cast(:u as uuid) and title <> '' and analysis <> '{}'::jsonb"), u)).scalars())
    return ([dict(r) | {"projects": [p for p in projects if p["roadmap_id"] == r["id"]], "form": r["id"] in forms} for r in rows],
            int(other_ticks), int(deleted))


# ---------------------------------------------------------------- deleting

async def erase_roadmap(session: AsyncSession, user_id: str, roadmap_id: UUID, stuck_after_minutes: int) -> int:
    """Delete one roadmap's content. Returns 1. Raises Refused: 404 not theirs, 403 public or curated, 409 a job is running, 503 not ready."""
    if not await is_ready(session):
        raise Refused(503, NOT_READY)
    await quota_repo.lock_user(session, user_id)          # the same lock a new job takes, so none can start while we delete
    access = await repo.roadmap_access(session, roadmap_id, user_id)
    if access is None:
        raise Refused(404, NOT_FOUND)
    if access.is_sample or access.is_curated or not access.is_owner:
        raise Refused(403, PROTECTED)
    ids = await _lock_deletable(session, user_id, roadmap_id)
    if not ids:
        raise Refused(404, NOT_FOUND)
    await _require_idle(session, ids, stuck_after_minutes)
    await _erase(session, ids)
    return len(ids)


async def erase_everything(session: AsyncSession, user_id: str, stuck_after_minutes: int) -> int:
    """Delete the content of all of this learner's roadmaps, all their ticks (on public roadmaps too) and their settings. Public and curated
    roadmaps themselves are left alone. Returns how many roadmaps were emptied."""
    if not await is_ready(session):
        raise Refused(503, NOT_READY)
    await quota_repo.lock_user(session, user_id)
    ids = await _lock_deletable(session, user_id)
    await _require_idle(session, ids, stuck_after_minutes)
    if ids:
        await _erase(session, ids)
    await _forget_person(session, user_id)
    return len(ids)


async def _lock_deletable(session: AsyncSession, user_id: str, roadmap_id: UUID | None = None) -> list[str]:
    """The learner's roadmaps that may be deleted (all, or just the one asked for). `for update` holds the rows until the transaction ends: a
    write that arrives meanwhile waits, and is then refused by the database."""
    one = "and id = cast(:r as uuid)" if roadmap_id else ""
    rows = await session.execute(
        text(f"""select id from roadmaps where user_id = cast(:u as uuid) and title <> '' and not is_sample and origin <> 'curated' {one}
                 order by id for update"""), {"u": user_id} | ({"r": str(roadmap_id)} if roadmap_id else {}))
    return [str(r[0]) for r in rows]


async def _forget_person(session: AsyncSession, user_id: str) -> None:
    """What is the learner's own wherever it is: their done marks, also on public roadmaps, and their settings."""
    await session.execute(text("delete from progress where user_id = cast(:u as uuid)"), {"u": user_id})
    await session.execute(text("delete from profiles where user_id = cast(:u as uuid)"), {"u": user_id})


async def _require_idle(session: AsyncSession, ids: list[str], stuck_after_minutes: int) -> None:
    """A job that has been silent for longer than the limit is treated as dead (the database still refuses anything it writes later)."""
    busy = (await session.execute(
        text(f"""select 1 from jobs where roadmap_id = {IDS} and status in ('queued', 'running')
                        and updated_at > now() - make_interval(mins => :stuck) limit 1"""),
        {"ids": ids, "stuck": stuck_after_minutes})).first()
    if busy is not None:
        raise Refused(409, BUSY)


async def _erase(session: AsyncSession, ids: list[str]) -> None:
    """The delete itself. The caller has checked that every id may be deleted and holds its row lock."""
    p = {"ids": ids}
    await _forget_cached_names(session, ids)             # first: it needs the topics and concept names that are about to go
    # A failed roadmap with no modules never took one of the day's places. Every other roadmap did, and must go on counting.
    await session.execute(
        text(f"""update roadmaps set status = case when status = 'failed' and not exists (select 1 from modules m where m.roadmap_id = roadmaps.id)
                                                   then 'failed' else 'draft' end where id = {IDS}"""), p)
    for table in ROADMAP_TABLES:
        await session.execute(text(f"delete from {table} where roadmap_id = {IDS}"), p)
    # Job rows: keep kind, dates and numbers. A dead 'running' job becomes 'failed', or touching its row here would make it look alive again.
    await session.execute(
        text(f"""update jobs set status = case when status in ('queued', 'running') then 'failed' else status end, stage = null,
                        error = case when error is null then null else coalesce(substring(error from '^([a-z_]+): '), 'other') || ': removed' end,
                        counts = coalesce((select jsonb_object_agg(e.key, e.value) from jsonb_each(jobs.counts) as e
                                           where jsonb_typeof(e.value) = 'number'), '{{}}'::jsonb)
                 where roadmap_id = {IDS}"""), p)
    await session.execute(
        text(f"""update roadmaps set title = '', topics = '{{}}', preferred_channels = '{{}}', intake = '{{}}', outline = '{{}}', plan = '{{}}',
                        review = '{{}}', analysis = '{{}}', erased_at = now() where id = {IDS}"""), p)


async def _forget_cached_names(session: AsyncSession, ids: list[str]) -> None:
    """Two shared caches are filed under names a learner's roadmap used: the market analysis under its topics, video ratings under a concept name."""
    await session.execute(
        text(f"""delete from market_snapshots s
                 where s.domain in (select array_to_string(r.topics, ', ') from roadmaps r where r.id = {IDS})
                   and not exists (select 1 from roadmaps o where o.title <> '' and not (o.id = {IDS}) and array_to_string(o.topics, ', ') = s.domain)"""),
        {"ids": ids})
    rows = (await session.execute(text(f"select title, (roadmap_id = {IDS}) as mine from concepts"), {"ids": ids})).all()
    gone = {title_key(title) for title, mine in rows if mine} - {title_key(title) for title, mine in rows if not mine}
    if gone:
        await session.execute(text("delete from segment_judgements where concept_key = any(cast(:keys as text[]))"), {"keys": sorted(gone)})
