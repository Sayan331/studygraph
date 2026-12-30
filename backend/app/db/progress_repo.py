"""Database operations for progress repo."""
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.jobs import LatestJob
from app.schemas.progress import ProgressSaved, ProgressSummary, RoadmapListItem, percent_of, summarize


async def load_summary(session: AsyncSession, roadmap_id: UUID, user_id: str | None) -> ProgressSummary:
    args = {"r": str(roadmap_id), "u": user_id}
    total = (await session.execute(text("select count(*) from concepts where roadmap_id = cast(:r as uuid) and removed_at is null"),
                                   {"r": args["r"]})).scalar()
    if user_id is None:
        return summarize(int(total or 0), [])
    rows = (await session.execute(
        text("""select g.concept_id from progress g join concepts c on c.id = g.concept_id and c.removed_at is null
                where g.user_id = cast(:u as uuid) and g.roadmap_id = cast(:r as uuid) and g.status = 'done' and g.segment_ref = ''"""), args)).all()
    return summarize(int(total or 0), [row[0] for row in rows])


async def set_done(session: AsyncSession, roadmap_id: UUID, concept_id: UUID, user_id: str, done: bool) -> ProgressSaved | None:
    owned = (await session.execute(
        text("""select 1 from concepts c join roadmaps r on r.id = c.roadmap_id
                where c.id = cast(:c as uuid) and c.roadmap_id = cast(:r as uuid) and c.removed_at is null
                      and (r.user_id = cast(:u as uuid) or r.is_sample)"""),
        {"c": str(concept_id), "r": str(roadmap_id), "u": user_id})).first()
    if owned is None:
        return None
    updated_at = (await session.execute(
        text("""insert into progress (user_id, roadmap_id, concept_id, segment_ref, status)
                values (cast(:u as uuid), cast(:r as uuid), cast(:c as uuid), '', :st)
                on conflict (user_id, concept_id, segment_ref) do update set status = excluded.status, updated_at = now()
                returning updated_at"""),
        {"u": user_id, "r": str(roadmap_id), "c": str(concept_id), "st": "done" if done else "not_started"})).scalar()
    return ProgressSaved(concept_id=concept_id, done=done, updated_at=updated_at, progress=await load_summary(session, roadmap_id, user_id))


async def list_roadmaps(session: AsyncSession, user_id: str) -> list[RoadmapListItem]:
    rows = (await session.execute(
        text("""select r.id, r.title, r.topics, r.status, r.created_at, r.origin = 'curated' as curated,
                       (select count(*) from modules m where m.roadmap_id = r.id
                           and (r.origin <> 'curated' or exists (select 1 from concepts c where c.module_id = m.id and c.removed_at is null))) as modules,
                       (select count(*) from modules m
                         where m.roadmap_id = r.id
                           and exists (select 1 from path_steps p join concepts c on c.id = p.concept_id where c.module_id = m.id)
                           and not exists (select 1 from path_steps p join concepts c on c.id = p.concept_id
                                           where c.module_id = m.id and p.built_at is null)) as prepared_modules,
                       (select count(*) from concepts c where c.roadmap_id = r.id and c.removed_at is null) as concepts,
                       (select count(*) from progress g join concepts c on c.id = g.concept_id and c.removed_at is null
                         where g.roadmap_id = r.id and g.user_id = cast(:u as uuid) and g.status = 'done' and g.segment_ref = '') as done,
                       j.id as job_id, j.kind as job_kind, j.status as job_status, j.stage as job_stage, j.module_id as job_module_id,
                       j.concept_id as job_concept_id, j.updated_at as job_updated_at
                from roadmaps r
                left join lateral (select id, kind, status, stage, counts->>'module_id' as module_id, counts->>'concept_id' as concept_id, updated_at
                                   from jobs where jobs.roadmap_id = r.id and jobs.user_id = cast(:u as uuid)
                                   order by created_at desc, id desc limit 1) j on true
                where (r.user_id = cast(:u as uuid) and (not r.is_sample or r.origin = 'curated') and r.title <> '' and r.origin <> 'project')
                      or (r.is_sample and exists (select 1 from progress t join concepts c on c.id = t.concept_id and c.removed_at is null
                                                  where t.roadmap_id = r.id and t.user_id = cast(:u as uuid) and t.status = 'done'
                                                        and t.segment_ref = ''))
                order by r.created_at desc"""),
        {"u": user_id})).mappings().all()
    return [RoadmapListItem(id=row["id"], title=row["title"], topics=list(row["topics"]), status=row["status"], created_at=row["created_at"],
                            modules=int(row["modules"]), prepared_modules=int(row["prepared_modules"]), concepts=int(row["concepts"]),
                            done=int(row["done"]), percent=percent_of(int(row["done"]), int(row["concepts"])), latest_job=_latest_job(row),
                            curated=bool(row.get("curated"))) for row in rows]


def _latest_job(row) -> LatestJob | None:
    if row.get("job_id") is None:
        return None
    return LatestJob(id=row["job_id"], kind=row["job_kind"], status=row["job_status"], stage=row["job_stage"], module_id=row["job_module_id"],
                     concept_id=row["job_concept_id"], updated_at=row["job_updated_at"])
