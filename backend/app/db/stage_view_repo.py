"""
stage_view_repo.py - a roadmap built subject by subject, read in the shape of the stage screens (the ones the curated roadmap uses).

Why this file exists:
- Ten subjects make a roadmap far too large for one graph. The stage screens already show stages, then modules, then concepts, so a roadmap
  with several subjects is read into the same shapes and the screens are shared.
- Unlike a curated roadmap, a stage here may still be empty (waiting, being planned, paused or failed), so every stage is listed with its
  state, and a study step is the generated kind: with the videos found for it, or an estimate while its module is not prepared.

Only the owner reads these (a generated roadmap is never a public sample). Nothing here writes.
"""
import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms import stages as rules
from app.db import path_repo, progress_repo, repo
from app.schemas.curated_view import ConceptExtra, CuratedOverview, ModuleLink, OutsideLink, OverviewModule, OverviewStage, StageView
from app.schemas.roadmaps import ConceptView, EdgeView, ModuleView, RoadmapView

BUILD_KINDS = ("build_stages", "write_notes")      # shown by the build notes, not by the job box of a module or concept


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def _head(session: AsyncSession, roadmap_id: UUID, user_id: str | None):
    if user_id is None:
        return None
    return (await session.execute(
        text("""select title, topics from roadmaps where id = cast(:r as uuid) and user_id = cast(:u as uuid) and title <> ''
                and origin = 'generated'"""), {"r": str(roadmap_id), "u": user_id})).mappings().first()


async def _stages(session: AsyncSession, roadmap_id: UUID) -> list[dict]:
    """The stages in order, with the state to show: "planning" with no build running (the server was restarted) reads as paused."""
    args = {"r": str(roadmap_id)}
    building = (await session.execute(
        text("select 1 from jobs where roadmap_id = cast(:r as uuid) and kind = 'build_stages' and status in ('queued', 'running')"), args)).first()
    rows = (await session.execute(
        text("select slug, title, state from roadmap_stages where roadmap_id = cast(:r as uuid) order by position"), args)).mappings().all()
    return [{"slug": r["slug"], "title": r["title"], "state": rules.shown_state(r["state"], building is not None)} for r in rows]


async def _modules(session: AsyncSession, roadmap_id: UUID) -> list[dict]:
    rows = await session.execute(text("select id, title, position, stage_slug from modules where roadmap_id = cast(:r as uuid) order by position"),
                                 {"r": str(roadmap_id)})
    return [dict(r) for r in rows.mappings()]


async def _notes_errors(session: AsyncSession, roadmap_id: UUID) -> dict[str, str]:
    """{stage: why the newest notes job of that stage failed}; a stage whose newest one did not fail is not listed."""
    rows = (await session.execute(
        text("""select counts->>'stage_slug' as stage_slug, status, error from jobs
                where roadmap_id = cast(:r as uuid) and kind = 'write_notes' order by created_at, id"""), {"r": str(roadmap_id)})).mappings().all()
    newest = {r["stage_slug"]: r for r in rows}
    return {stage: repo.split_error(r["error"])[1] or "The notes were not written." for stage, r in newest.items() if r["status"] == "failed"}


async def load_overview(session: AsyncSession, roadmap_id: UUID, user_id: str | None) -> CuratedOverview | None:
    """None unless this is the viewer's own roadmap and it has stages."""
    head = await _head(session, roadmap_id, user_id)
    if head is None:
        return None
    stages = await _stages(session, roadmap_id)
    if not stages:
        return None
    args = {"r": str(roadmap_id)}
    modules = await _modules(session, roadmap_id)
    concepts = (await session.execute(
        text("""select id, module_id, interview_first, description <> '' as written from concepts
                where roadmap_id = cast(:r as uuid) and removed_at is null order by slug"""), args)).mappings().all()
    links = (await session.execute(
        text("""select distinct s.module_id as source, t.module_id as target
                from concept_edges e join concepts s on s.id = e.source_id join concepts t on t.id = e.target_id
                where e.roadmap_id = cast(:r as uuid) and e.kind = 'prerequisite' and s.module_id <> t.module_id
                order by 1, 2"""), args)).mappings().all()
    errors = await _notes_errors(session, roadmap_id)

    held: dict = {}
    for concept in concepts:
        held.setdefault(concept["module_id"], []).append(concept)
    out = []
    for stage in stages:
        mine = [m for m in modules if m["stage_slug"] == stage["slug"] and m["id"] in held]
        unwritten = sum(not c["written"] for m in mine for c in held[m["id"]])
        out.append(OverviewStage(
            id=stage["slug"], title=stage["title"], state=stage["state"], unwritten=unwritten,
            notes_error=errors.get(stage["slug"], "") if unwritten else "",
            modules=[OverviewModule(id=m["id"], title=m["title"], position=m["position"], concept_ids=[c["id"] for c in held[m["id"]]],
                                    interview_ids=[c["id"] for c in held[m["id"]] if c["interview_first"]]) for m in mine]))
    return CuratedOverview(
        id=roadmap_id, title=head["title"], topics=list(head["topics"]), built=True, stages=out, links=[ModuleLink(**r) for r in links],
        progress=await progress_repo.load_summary(session, roadmap_id, user_id))


async def load_stage(session: AsyncSession, roadmap_id: UUID, stage_id: str, user_id: str | None) -> StageView | None:
    """One planned stage: its modules, concepts, the edges between them, its study steps, and the prerequisites that cross into other stages."""
    head = await _head(session, roadmap_id, user_id)
    if head is None:
        return None
    stages = {s["slug"]: s["title"] for s in await _stages(session, roadmap_id)}
    if stage_id not in stages:
        return None
    all_modules = {m["id"]: m for m in await _modules(session, roadmap_id)}
    mods = [str(i) for i, m in all_modules.items() if m["stage_slug"] == stage_id]
    if not mods:
        return None
    ids = {"r": str(roadmap_id), "mods": mods}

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

    inside, outside = [], []
    for e in edges:
        source_in, target_in = e["source_module"] in shown, e["target_module"] in shown
        if source_in and target_in:
            inside.append(EdgeView(source=e["source"], target=e["target"], kind=e["kind"]))
        elif e["kind"] == "prerequisite":
            direction, near, far = ("needs", "target", "source") if target_in else ("unlocks", "source", "target")
            other = all_modules[e[f"{far}_module"]]
            outside.append(OutsideLink(concept_slug=e[near], direction=direction, slug=e[far], title=e[f"{far}_title"], module_id=other["id"],
                                       module_title=other["title"], stage_id=other["stage_slug"], stage_title=stages.get(other["stage_slug"], ""),
                                       interview_first=e[f"{far}_interview"]))

    path = await path_repo.load_path(session, roadmap_id, user_id)
    steps = [s for s in (path.steps if path else []) if s.module_id in shown]
    latest = await repo.latest_job(session, roadmap_id, user_id)
    if latest is not None and latest.kind in BUILD_KINDS:
        latest = None
    roadmap = RoadmapView(
        id=roadmap_id, title=head["title"], topics=list(head["topics"]), status="ready", learner_profile=None, is_sample=False,
        progress=await progress_repo.load_summary(session, roadmap_id, user_id), latest_job=latest,
        modules=[ModuleView(id=m["id"], title=m["title"], position=m["position"]) for m in all_modules.values() if m["id"] in shown],
        concepts=[ConceptView(**{**{k: v for k, v in c.items() if k not in ("priority", "interview_first", "practice")},
                                 "interview_questions": _json(c["interview_questions"]), "key_terms": list(c["key_terms"])}) for c in concepts],
        edges=inside, study_order=[v.concept_slug for v in steps])
    extras = {c["slug"]: ConceptExtra(priority=c["priority"], interview_first=c["interview_first"], practice=_json(c["practice"]) or [])
              for c in concepts}
    return StageView(stage_id=stage_id, title=stages[stage_id], roadmap=roadmap, steps=steps, outside=outside, extras=extras)
