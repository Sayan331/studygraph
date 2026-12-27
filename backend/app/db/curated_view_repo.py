"""
curated_view_repo.py - the reads behind a curated roadmap's screens: the overview, and one stage (needs migration 013).

Why this file exists:
- It is the only way a curated roadmap is read over the API; `repo.load_roadmap` and `path_repo.load_path` refuse one.
- The rule for who may read it is the same as for any roadmap: its owner, or anybody if it is flagged as a public sample. Both functions
  return None otherwise, and the route answers 401 or 404.
- Hidden concepts (`removed_at`) are never returned.

Writing is in curated_repo.py (the importer). Nothing here writes.
"""
import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms.curated_view import curated_step, overview_stages, study_time
from app.db import progress_repo
from app.schemas.curated_view import ConceptExtra, CuratedOverview, ModuleLink, OutsideLink, StageView
from app.schemas.roadmaps import ConceptView, EdgeView, ModuleView, RoadmapView


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def _head(session: AsyncSession, roadmap_id: UUID, viewer_id: str | None):
    return (await session.execute(
        text("""select title, topics, is_sample, plan from roadmaps
                where id = cast(:r as uuid) and (user_id = cast(:u as uuid) or is_sample) and origin = 'curated'"""),
        {"r": str(roadmap_id), "u": viewer_id})).mappings().first()


async def _modules(session: AsyncSession, args: dict) -> list[dict]:
    rows = await session.execute(text("select id, title, position, stage_slug from modules where roadmap_id = cast(:r as uuid) order by position"), args)
    return [dict(r) for r in rows.mappings()]


async def load_overview(session: AsyncSession, roadmap_id: UUID, viewer_id: str | None) -> CuratedOverview | None:
    head = await _head(session, roadmap_id, viewer_id)
    if head is None:
        return None
    args = {"r": str(roadmap_id)}
    modules = await _modules(session, args)
    concepts = [{**r, "practice": _json(r["practice"]) or [], "items": _json(r["chosen_segments"]) or []} for r in (await session.execute(
        text("""select c.id, c.module_id, c.interview_first, c.practice, p.chosen_segments
                from concepts c left join path_steps p on p.concept_id = c.id
                where c.roadmap_id = cast(:r as uuid) and c.removed_at is null order by c.slug"""), args)).mappings()]
    links = (await session.execute(
        text("""select distinct s.module_id as source, t.module_id as target
                from concept_edges e join concepts s on s.id = e.source_id join concepts t on t.id = e.target_id
                where e.roadmap_id = cast(:r as uuid) and e.kind = 'prerequisite' and s.module_id <> t.module_id
                      and s.removed_at is null and t.removed_at is null
                order by 1, 2"""), args)).mappings().all()
    plan = _json(head["plan"]) or {}
    stages = overview_stages(plan, modules, concepts)
    return CuratedOverview(
        id=roadmap_id, title=head["title"], topics=list(head["topics"]), is_sample=bool(head["is_sample"]),
        stages=stages, links=[ModuleLink(**r) for r in links],
        sources=plan.get("sources") or [], sources_note=plan.get("sources_note") or "", author_hours=plan.get("author_hours"),
        time=study_time(concepts, sum(s.project.minutes for s in stages if s.project)),
        interview_time=study_time([c for c in concepts if c["interview_first"]]),
        progress=await progress_repo.load_summary(session, roadmap_id, viewer_id))


async def load_stage(session: AsyncSession, roadmap_id: UUID, stage_id: str, viewer_id: str | None) -> StageView | None:
    """One stage: its modules, concepts, the edges between them, its study steps, and the prerequisites that cross into other stages."""
    head = await _head(session, roadmap_id, viewer_id)
    if head is None:
        return None
    stages = {s["id"]: s["title"] for s in (_json(head["plan"]) or {}).get("stages", [])}
    if stage_id not in stages:
        return None
    args = {"r": str(roadmap_id)}
    all_modules = {m["id"]: m for m in await _modules(session, args)}
    in_stage = [m for m in all_modules.values() if m["stage_slug"] == stage_id]
    if not in_stage:
        return None
    ids = {**args, "mods": [str(m["id"]) for m in in_stage]}

    concepts = (await session.execute(
        text("""select id, slug, title, module_id, level, description, why_it_matters, relates_to_summary, key_terms,
                       interview_questions, est_minutes, market_weight, priority, interview_first, practice
                from concepts where roadmap_id = cast(:r as uuid) and removed_at is null and module_id = any(cast(:mods as uuid[]))
                order by slug"""), ids)).mappings().all()
    shown = {c["module_id"] for c in concepts}
    if not shown:
        return None
    edges = (await session.execute(
        text("""select s.slug as source, t.slug as target, e.kind, s.module_id as source_module, t.module_id as target_module,
                       s.title as source_title, t.title as target_title, s.interview_first as source_interview, t.interview_first as target_interview
                from concept_edges e join concepts s on s.id = e.source_id join concepts t on t.id = e.target_id
                where e.roadmap_id = cast(:r as uuid) and s.removed_at is null and t.removed_at is null
                      and (s.module_id = any(cast(:mods as uuid[])) or t.module_id = any(cast(:mods as uuid[])))
                order by s.slug, t.slug, e.kind"""), ids)).mappings().all()
    steps = (await session.execute(
        text("""select p.position, p.why_next, p.chosen_segments, c.id as concept_id, c.slug, c.title, c.module_id, c.level, c.est_minutes
                from path_steps p join concepts c on c.id = p.concept_id
                where p.roadmap_id = cast(:r as uuid) and c.removed_at is null and c.module_id = any(cast(:mods as uuid[]))
                order by p.position"""), ids)).mappings().all()

    inside_edges, outside = [], []
    for e in edges:
        source_in, target_in = e["source_module"] in shown, e["target_module"] in shown
        if source_in and target_in:
            inside_edges.append(EdgeView(source=e["source"], target=e["target"], kind=e["kind"]))
        elif e["kind"] == "prerequisite":
            direction, near, far = ("needs", "target", "source") if target_in else ("unlocks", "source", "target")
            other = all_modules[e[f"{far}_module"]]
            outside.append(OutsideLink(concept_slug=e[near], direction=direction, slug=e[far], title=e[f"{far}_title"], module_id=other["id"],
                                       module_title=other["title"], stage_id=other["stage_slug"], stage_title=stages.get(other["stage_slug"], ""),
                                       interview_first=e[f"{far}_interview"]))

    progress = await progress_repo.load_summary(session, roadmap_id, viewer_id)
    done = set(progress.done_concept_ids)
    views = [curated_step(dict(s), _json(s["chosen_segments"]), s["concept_id"] in done) for s in steps]
    roadmap = RoadmapView(
        id=roadmap_id, title=head["title"], topics=list(head["topics"]), status="ready", learner_profile=None,
        is_sample=bool(head["is_sample"]), progress=progress,
        modules=[ModuleView(id=m["id"], title=m["title"], position=m["position"]) for m in in_stage if m["id"] in shown],
        concepts=[ConceptView(**{**{k: v for k, v in c.items() if k != "practice"},          # sent in `extras`
                                 "interview_questions": _json(c["interview_questions"]), "key_terms": list(c["key_terms"])}) for c in concepts],
        edges=inside_edges, study_order=[v.concept_slug for v in views])
    extras = {c["slug"]: ConceptExtra(priority=c["priority"], interview_first=c["interview_first"], practice=_json(c["practice"]) or [])
              for c in concepts}
    return StageView(stage_id=stage_id, title=stages[stage_id], roadmap=roadmap, steps=views, outside=outside, extras=extras)
