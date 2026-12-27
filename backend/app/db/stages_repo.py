"""
stages_repo.py - the database side of a roadmap with several subjects: its stages, and writing one stage's plan and content into the roadmap.

Why this file exists:
- A subject's PLAN (modules, topics, links, order) and its CONTENT (the notes of each topic) are written by two separate functions. `write_stage`
  makes the topics with empty notes; `write_content` fills them in. So the content can come from the model when a stage is first opened, and could
  as well come from a file somebody uploads.
- The tables exist already (001 and migration 014): no schema change.

Things a beginner may find surprising:
- Module and path positions must be unique in a roadmap. To put a new stage in the middle, every position is first made negative and then given
  its new number.
- No function here commits: the caller puts each action in one transaction.
"""
import json
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repo import format_error
from app.schemas.graph import ConceptDetail, ConceptOutline

STOPPED = "You stopped this. What was finished is kept; press Continue to go on."


async def create_roadmap(session: AsyncSession, user_id: str, *, title: str, topics: list[str], intake_json: str, planner: str) -> UUID:
    """An empty roadmap that will get one stage per subject."""
    roadmap_id = uuid4()
    await session.execute(
        text("""insert into roadmaps (id, user_id, title, topics, status, intake, plan)
                values (cast(:r as uuid), cast(:u as uuid), :title, cast(:topics as text[]), 'planning', cast(:i as jsonb),
                        jsonb_build_object('planner', cast(:planner as text)))"""),
        {"r": str(roadmap_id), "u": user_id, "title": title[:200], "topics": topics[:5], "i": intake_json, "planner": planner})
    return roadmap_id


async def add_stage(session: AsyncSession, roadmap_id: UUID, *, slug: str, title: str, position: int, level: str | None, reason: str,
                    plan: dict) -> None:
    """A stage that still has to be planned."""
    await session.execute(
        text("""insert into roadmap_stages (roadmap_id, slug, title, position, level, reason, state, plan)
                values (cast(:r as uuid), :slug, :title, :position, :level, :reason, 'waiting', cast(:plan as jsonb))"""),
        {"r": str(roadmap_id), "slug": slug, "title": title[:120], "position": position, "level": level, "reason": reason[:500],
         "plan": json.dumps(plan, ensure_ascii=False)})


async def set_stage(session: AsyncSession, roadmap_id: UUID, slug: str, *, state: str | None = None, patch: dict | None = None,
                    basic: bool | None = None) -> None:
    """Change a stage's state, and/or add keys to its plan (a key that exists is replaced)."""
    await session.execute(
        text("""update roadmap_stages set state = coalesce(cast(:state as text), state), basic = coalesce(cast(:basic as boolean), basic),
                       plan = coalesce(plan, '{}'::jsonb) || cast(:patch as jsonb)
                where roadmap_id = cast(:r as uuid) and slug = :s"""),
        {"r": str(roadmap_id), "s": slug, "state": state, "basic": basic, "patch": json.dumps(patch or {}, ensure_ascii=False)})


async def add_saved_steps(session: AsyncSession, roadmap_id: UUID, slug: str, steps: dict) -> None:
    """The area planner's finished steps, kept per stage (plan.saved), so that subjects never overwrite each other."""
    await session.execute(
        text("""update roadmap_stages set plan = jsonb_set(coalesce(plan, '{}'::jsonb), '{saved}',
                       coalesce(plan->'saved', '{}'::jsonb) || cast(:steps as jsonb))
                where roadmap_id = cast(:r as uuid) and slug = :s"""),
        {"r": str(roadmap_id), "s": slug, "steps": json.dumps(steps, ensure_ascii=False)})


async def set_status(session: AsyncSession, roadmap_id: UUID) -> None:
    """"ready" as soon as one stage can be studied; "planning" while nothing is ready and a build may still come."""
    await session.execute(
        text("""update roadmaps set status = case
                    when exists (select 1 from roadmap_stages s where s.roadmap_id = roadmaps.id and s.state = 'ready') then 'ready'
                    when exists (select 1 from jobs j where j.roadmap_id = roadmaps.id and j.status in ('queued', 'running')) then 'planning'
                    else 'failed' end
                where id = cast(:r as uuid)"""),
        {"r": str(roadmap_id)})


async def existing_topics(session: AsyncSession, roadmap_id: UUID, besides: str) -> list[dict]:
    """The topics of every stage but `besides`: {id, title, stage (slug)}."""
    rows = await session.execute(
        text("""select c.id, c.title, m.stage_slug from concepts c join modules m on m.id = c.module_id
                where c.roadmap_id = cast(:r as uuid) and c.removed_at is null and m.stage_slug is not null and m.stage_slug <> :s
                order by m.position, c.slug"""),
        {"r": str(roadmap_id), "s": besides})
    return [{"id": str(r[0]), "title": r[1], "stage": r[2]} for r in rows]


async def has_content(session: AsyncSession, roadmap_id: UUID, stage: str) -> bool:
    """True once the stage's topics are in the roadmap (a retry must not write them twice)."""
    row = await session.execute(
        text("select 1 from modules where roadmap_id = cast(:r as uuid) and stage_slug = :s limit 1"), {"r": str(roadmap_id), "s": stage})
    return row.first() is not None


async def write_stage(session: AsyncSession, roadmap_id: UUID, stage: str, outline: ConceptOutline, order: list[str],
                      priorities: dict[str, tuple[str, int]], links: list[tuple[str, str]]) -> None:
    """Add one stage's plan to the roadmap: its modules, topics (with empty notes), links and study steps, after everything that is there.
    `links`: (id of an earlier concept, slug in this outline that needs it)."""
    r = {"r": str(roadmap_id)}
    last = (await session.execute(text("select coalesce(max(position), 0) from modules where roadmap_id = cast(:r as uuid)"), r)).scalar()
    module_ids = {}
    for i, module in enumerate(outline.modules, 1):
        module_ids[module.slug] = str((await session.execute(
            text("""insert into modules (roadmap_id, slug, title, stage_slug, position, resolved)
                    values (cast(:r as uuid), :slug, :title, :stage, :position, false) returning id"""),
            {**r, "slug": f"{stage}.{module.slug}", "title": module.title, "stage": stage, "position": last + i})).scalar())

    ids = {}
    for c in outline.concepts:
        priority, rank = priorities.get(c.slug, ("good", None))
        ids[c.slug] = str((await session.execute(
            text("""insert into concepts (roadmap_id, module_id, slug, title, level, description, est_minutes, market_weight, priority,
                                          interview_first, rank)
                    values (cast(:r as uuid), cast(:m as uuid), :slug, :title, :level, '', :minutes, :weight, :priority, :first, :rank)
                    returning id"""),
            {**r, "m": module_ids[c.module], "slug": f"{stage}.{c.slug}", "title": c.title, "level": c.level, "minutes": c.est_minutes,
             "weight": c.market_weight, "priority": priority, "first": priority == "must", "rank": rank})).scalar())

    edges = {(ids[e.source], ids[e.target], e.kind) for e in outline.edges} | {(source, ids[target], "prerequisite") for source, target in links}
    if edges:
        await session.execute(
            text("""insert into concept_edges (roadmap_id, source_id, target_id, kind)
                    values (cast(:r as uuid), cast(:s as uuid), cast(:t as uuid), :kind) on conflict do nothing"""),
            [{**r, "s": s, "t": t, "kind": kind} for s, t, kind in sorted(edges)])
    start = (await session.execute(text("select coalesce(max(position), 0) from path_steps where roadmap_id = cast(:r as uuid)"), r)).scalar()
    await session.execute(
        text("insert into path_steps (roadmap_id, position, concept_id) values (cast(:r as uuid), :p, cast(:c as uuid))"),
        [{**r, "p": start + i, "c": ids[slug]} for i, slug in enumerate(order, 1)])


async def write_content(session: AsyncSession, roadmap_id: UUID, stage: str, details: dict[str, ConceptDetail]) -> int:
    """The notes of some topics of one stage ({concept slug inside the stage: text}). A topic that already has notes keeps them."""
    written = 0
    for slug, d in details.items():
        result = await session.execute(
            text("""update concepts set description = :description, why_it_matters = :why, relates_to_summary = :rel,
                           key_terms = cast(:terms as text[]), interview_questions = cast(:qs as jsonb)
                    where roadmap_id = cast(:r as uuid) and slug = :slug and description = ''"""),
            {"r": str(roadmap_id), "slug": f"{stage}.{slug}", "description": d.description[:4000], "why": d.why_it_matters[:2000],
             "rel": d.relates_to_summary[:2000], "terms": d.key_terms,
             "qs": json.dumps([q.model_dump(mode="json") for q in d.interview_questions], ensure_ascii=False)})
        written += result.rowcount or 0
    return written


async def stage_counts(session: AsyncSession, roadmap_id: UUID) -> dict[str, tuple[int, int, int]]:
    """{stage: (topics, topics with notes, planned minutes)}."""
    rows = await session.execute(
        text("""select m.stage_slug, count(*), count(*) filter (where c.description <> ''), coalesce(sum(c.est_minutes), 0)
                from concepts c join modules m on m.id = c.module_id
                where c.roadmap_id = cast(:r as uuid) and c.removed_at is null and m.stage_slug is not null group by m.stage_slug"""),
        {"r": str(roadmap_id)})
    return {r[0]: (int(r[1]), int(r[2]), int(r[3])) for r in rows}


async def stage_concepts(session: AsyncSession, roadmap_id: UUID, stage: str) -> list[dict]:
    """A stage's topics: {slug (inside the stage), title, level, module (slug inside the stage), module_title, est_minutes, written, quote}."""
    rows = await session.execute(
        text("""select c.slug, c.title, c.level, m.slug as module, m.title as module_title, c.est_minutes, c.description <> '' as written,
                       c.seen_in
                from concepts c join modules m on m.id = c.module_id
                where c.roadmap_id = cast(:r as uuid) and m.stage_slug = :s and c.removed_at is null order by m.position, c.slug"""),
        {"r": str(roadmap_id), "s": stage})
    out = []
    for row in rows.mappings():
        notes = json.loads(row["seen_in"]) if isinstance(row["seen_in"], str) else row["seen_in"] or []
        out.append({"slug": row["slug"].removeprefix(f"{stage}."), "title": row["title"], "level": row["level"],
                    "module": row["module"].removeprefix(f"{stage}."), "module_title": row["module_title"], "est_minutes": row["est_minutes"],
                    "written": row["written"], "quote": next((n.get("quote", "") for n in notes if n.get("kind") == "extra"), "")})
    return out


async def stage_needs(session: AsyncSession, roadmap_id: UUID) -> dict[str, set[str]]:
    """{stage: the stages it needs a topic from}, from the prerequisite links that cross stages."""
    rows = await session.execute(
        text("""select distinct t.stage_slug, s.stage_slug from concept_edges e
                join concepts a on a.id = e.source_id join modules s on s.id = a.module_id
                join concepts b on b.id = e.target_id join modules t on t.id = b.module_id
                where e.roadmap_id = cast(:r as uuid) and e.kind = 'prerequisite' and s.stage_slug <> t.stage_slug"""),
        {"r": str(roadmap_id)})
    needs: dict[str, set[str]] = {}
    for stage, before in rows:
        needs.setdefault(stage, set()).add(before)
    return needs


async def reorder(session: AsyncSession, roadmap_id: UUID, stages: list[str]) -> None:
    """Put the stages, their modules and their study steps in the order of `stages` (slugs). Inside a stage nothing moves."""
    r = {"r": str(roadmap_id)}
    place = {slug: i for i, slug in enumerate(stages, 1)}
    for slug, position in place.items():
        await session.execute(text("update roadmap_stages set position = :p where roadmap_id = cast(:r as uuid) and slug = :s"),
                              {**r, "p": position, "s": slug})
    modules = (await session.execute(
        text("select id, stage_slug, position from modules where roadmap_id = cast(:r as uuid)"), r)).all()
    steps = (await session.execute(
        text("""select p.concept_id, m.stage_slug, p.position from path_steps p join concepts c on c.id = p.concept_id
                join modules m on m.id = c.module_id where p.roadmap_id = cast(:r as uuid)"""), r)).all()
    for table, key, rows in (("modules", "id", modules), ("path_steps", "concept_id", steps)):
        await session.execute(text(f"update {table} set position = -position where roadmap_id = cast(:r as uuid)"), r)
        ordered = sorted(rows, key=lambda row: (place.get(row[1], 0), row[2]))
        if ordered:
            await session.execute(
                text(f"update {table} set position = :p where roadmap_id = cast(:r as uuid) and {key} = cast(:i as uuid)"),
                [{**r, "p": p, "i": str(row[0])} for p, row in enumerate(ordered, 1)])


async def stop_jobs(session: AsyncSession, roadmap_id: UUID) -> int:
    """Mark this roadmap's running build and notes jobs as stopped. The job itself looks before every save and writes nothing more."""
    result = await session.execute(
        text("""update jobs set status = 'failed', error = :e where roadmap_id = cast(:r as uuid)
                and kind in ('build_stages', 'write_notes') and status in ('queued', 'running')"""),
        {"r": str(roadmap_id), "e": format_error("stopped", STOPPED)})
    return result.rowcount or 0


async def job_active(session: AsyncSession, job_id: UUID) -> bool:
    row = await session.execute(text("select 1 from jobs where id = cast(:j as uuid) and status in ('queued', 'running')"), {"j": str(job_id)})
    return row.first() is not None


async def active_jobs(session: AsyncSession, roadmap_id: UUID) -> list[dict]:
    """The queued or running jobs of one roadmap: {id, kind, stage_slug (for a notes job)}."""
    rows = await session.execute(
        text("""select id, kind, counts->>'stage_slug' as stage_slug from jobs where roadmap_id = cast(:r as uuid)
                and status in ('queued', 'running') order by created_at"""), {"r": str(roadmap_id)})
    return [dict(r) for r in rows.mappings()]


async def stages_planned_today(session: AsyncSession, user_id: str) -> int:
    """How many stages this learner's builds have planned since 00:00 UTC (copies of prepared subjects do not count)."""
    row = await session.execute(
        text("""select coalesce(sum((counts->>'stages_planned')::int), 0) from jobs
                where user_id = cast(:u as uuid) and kind = 'build_stages'
                  and created_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'"""), {"u": user_id})
    return int(row.scalar())


async def create_notes_job(session: AsyncSession, roadmap_id: UUID, user_id: str, stage: str) -> UUID:
    job_id = uuid4()
    await session.execute(
        text("""insert into jobs (id, roadmap_id, user_id, kind, status, counts)
                values (cast(:id as uuid), cast(:r as uuid), cast(:u as uuid), 'write_notes', 'queued',
                        jsonb_build_object('stage_slug', cast(:s as text)))"""),
        {"id": str(job_id), "r": str(roadmap_id), "u": user_id, "s": stage})
    return job_id
