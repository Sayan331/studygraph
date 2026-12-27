"""
repo.py - every database read and write for roadmaps and jobs, in one place.

Why this file exists:
- The rest of the app never writes SQL. Agents produce Pydantic objects; these functions turn them
  into rows (and back), using only the tables from 001_init.sql / 003 (no schema changes).
- Every function takes an `AsyncSession` and does NOT commit: the caller decides the transaction
  (`async with session.begin():`), so a roadmap is saved completely or not at all.

Things a beginner may find surprising:
- The database has no column for the architect's module slug, so a loaded roadmap names a concept's
  module by the module's id (RoadmapView.module_id); concepts, edges and the study order keep their
  real slugs.
- The job's error is stored as "<kind>: <message>" in the single `error` column and split again on
  reading, to avoid a schema change.
- Resuming a failed job needs the architect's outline back, but the tables store neither module slugs nor the
  concepts' one-line summaries. So the whole outline is saved as one jsonb document in `roadmaps.outline`
  (migration 005) the moment step 1 finishes, and `load_resume_state` reads it from there. A concept row
  with `description = ''` is "details missing"; every other column keeps its normal meaning.
- The area-by-area planner keeps every step's answer in `roadmaps.plan` (one top-level key per step), so a retry
  asks only for what is not there.
- The learner's LLM key never reaches this file.
- The market snapshot goes to the shared `market_snapshots` table (one row per analysis, not tied to a
  roadmap); a roadmap does not point at it.
"""
import json
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.architect import ArchitectProgress, study_order
from app.db import progress_repo, quota_repo
from app.schemas.graph import (
    ConceptDetail, ConceptGraph, ConceptOutline, Edge, MarketSnapshot,
)
from app.schemas.jobs import JobStatus, LatestJob
from app.schemas.profile import Intake, LearnerProfile
from app.schemas.roadmaps import ConceptView, EdgeView, ModuleView, RoadmapView

_UNSET: Any = object()
DEFAULT_REGION = "india+remote"


def _json(value: Any) -> Any:
    """asyncpg hands jsonb back as text for raw SQL; turn it into Python objects."""
    return json.loads(value) if isinstance(value, str) else value


# ---------------------------------------------------------------- roadmap + job rows

async def create_roadmap_and_job(session: AsyncSession, user_id: str, intake: Intake) -> tuple[UUID, UUID]:
    """Insert the roadmap (status 'planning') and its 'generate' job (status 'queued')."""
    roadmap_id, job_id = uuid4(), uuid4()
    await session.execute(
        text("""insert into roadmaps (id, user_id, title, topics, status, preferred_channels, intake)
                values (cast(:id as uuid), cast(:uid as uuid), :title, cast(:topics as text[]), 'planning',
                        cast(:channels as text[]), cast(:intake as jsonb))"""),
        # trimmed before cutting, so the 200 characters kept can never be spaces only (an empty title means "content deleted")
        {"id": str(roadmap_id), "uid": user_id, "title": ", ".join(t.strip() for t in intake.topics)[:200],
         "topics": intake.topics, "channels": intake.preferred_channels, "intake": intake.model_dump_json()},
    )
    job_id = await create_job(session, roadmap_id, user_id, job_id)
    return roadmap_id, job_id


async def create_job(session: AsyncSession, roadmap_id: UUID, user_id: str, job_id: UUID | None = None) -> UUID:
    """Insert a queued 'generate' job for an existing roadmap (the first job, or a retry)."""
    job_id = job_id or uuid4()
    await session.execute(
        text("""insert into jobs (id, roadmap_id, user_id, kind, status)
                values (cast(:id as uuid), cast(:rid as uuid), cast(:uid as uuid), 'generate', 'queued')"""),
        {"id": str(job_id), "rid": str(roadmap_id), "uid": user_id},
    )
    return job_id


async def has_active_job(session: AsyncSession, roadmap_id: UUID, *, besides_builds: bool = False) -> bool:
    """True while a job of this roadmap is queued or running (a retry would run twice at once). `besides_builds`: a build that is still planning
    later subjects does not count, so a finished stage can be studied and prepared meanwhile."""
    other = " and kind <> 'build_stages'" if besides_builds else ""
    row = (await session.execute(
        text(f"select 1 from jobs where roadmap_id = cast(:rid as uuid) and status in ('queued', 'running'){other} limit 1"),
        {"rid": str(roadmap_id)})).first()
    return row is not None


async def set_roadmap_status(session: AsyncSession, roadmap_id: UUID, status: str) -> None:
    await session.execute(
        text("update roadmaps set status = :s where id = cast(:id as uuid)"), {"s": status, "id": str(roadmap_id)}
    )


async def save_outline(session: AsyncSession, roadmap_id: UUID, outline: ConceptOutline) -> None:
    """Keep the architect's step-1 result, so a retry can skip the slow strong-tier outline call."""
    await session.execute(
        text("update roadmaps set outline = cast(:o as jsonb) where id = cast(:id as uuid)"),
        {"o": outline.model_dump_json(), "id": str(roadmap_id)},
    )


async def save_details(session: AsyncSession, roadmap_id: UUID, details: dict[str, ConceptDetail]) -> None:
    """Keep finished module details as planning goes, beside the outline. They are merged in, so two modules finishing together cannot
    overwrite each other, and the roadmap's concepts are not touched until planning ends."""
    await session.execute(
        text("""update roadmaps set outline = jsonb_set(outline, '{details}', coalesce(outline->'details', '{}'::jsonb) || cast(:d as jsonb))
                where id = cast(:id as uuid)"""),
        {"d": json.dumps({slug: d.model_dump(mode="json") for slug, d in details.items()}), "id": str(roadmap_id)},
    )


async def merge_plan(session: AsyncSession, roadmap_id: UUID, patch: dict[str, Any]) -> None:
    """Save finished planner steps in `roadmaps.plan`. Only the keys given are replaced, so steps finishing together cannot overwrite each other."""
    await session.execute(
        text("update roadmaps set plan = plan || cast(:p as jsonb) where id = cast(:id as uuid)"),
        {"p": json.dumps(patch, ensure_ascii=False), "id": str(roadmap_id)},
    )


async def set_concept_priority(session: AsyncSession, roadmap_id: UUID, priorities: dict[str, tuple[str, int]]) -> None:
    """{concept slug: (priority, rank)}, written after the graph itself."""
    await session.execute(
        text("update concepts set priority = :p, rank = :r where roadmap_id = cast(:rid as uuid) and slug = :slug"),
        [{"rid": str(roadmap_id), "slug": slug, "p": priority, "r": rank} for slug, (priority, rank) in priorities.items()],
    )


async def update_job(
    session: AsyncSession, job_id: UUID, *, status: str = _UNSET, stage: str | None = _UNSET,
    counts: dict[str, int] = _UNSET, error: str | None = _UNSET, only_active: bool = False,
) -> None:
    """Change only the fields that are given (updated_at is kept current by a trigger). `only_active`: leave a job that is already over (one the
    learner stopped) as it is.

    `counts` replaces the row's counts EXCEPT what was written on the row while the job ran: the credit figures (only another purchase or
    refund may change them), the video rating results, the day's prompt pack uploads (db/pack_repo.py), and which module or concept the job is
    for. So a job that ends, fails or is retried cannot lose or double them."""
    sets, params = [], {"id": str(job_id)}
    if status is not _UNSET:
        sets.append("status = :status"); params["status"] = status
    if stage is not _UNSET:
        sets.append("stage = :stage"); params["stage"] = stage
    if counts is not _UNSET:
        sets.append("""counts = cast(:counts as jsonb) || coalesce((select jsonb_object_agg(e.key, e.value) from jsonb_each(jobs.counts) as e
                       where e.key in ('credits_used', 'module_id', 'concept_id', 'project_id', 'stage_slug') or starts_with(e.key, 'credits_module') or starts_with(e.key, 'rating_module') or starts_with(e.key, 'pack_')), '{}'::jsonb)"""); params["counts"] = json.dumps(counts)
    if error is not _UNSET:
        sets.append("error = :error"); params["error"] = error
    if sets:
        active = " and status in ('queued', 'running')" if only_active else ""
        await session.execute(text(f"update jobs set {', '.join(sets)} where id = cast(:id as uuid){active}"), params)


async def record_job_rating(session: AsyncSession, job_id: UUID, module_id: str, outcome: dict) -> None:
    """What the video rating of one module gave (used / timed out / failed, seconds, ratings), added to the job's counts as it happens."""
    await session.execute(
        text("update jobs set counts = counts || jsonb_build_object(cast(:k as text), cast(:v as jsonb)) where id = cast(:id as uuid)"),
        {"k": f"rating_module:{module_id}", "v": json.dumps(outcome), "id": str(job_id)})


def format_error(kind: str, message: str) -> str:
    return f"{kind}: {message}"[:1000]


def split_error(error: str | None) -> tuple[str | None, str | None]:
    """'timeout: The model did not answer' -> ('timeout', 'The model did not answer')."""
    if not error:
        return None, None
    kind, sep, message = error.partition(": ")
    return (kind, message) if sep and kind.replace("_", "").isalnum() else ("other", error)


def job_target(module_id: UUID | None = None, concept_id: UUID | None = None) -> str:
    """The first `counts` of a module job: what it is working on, so a page opened later can show it in the right place."""
    ids = {"module_id": module_id, "concept_id": concept_id}
    return json.dumps({k: str(v) for k, v in ids.items() if v is not None})


async def latest_job(session: AsyncSession, roadmap_id: UUID, user_id: str) -> LatestJob | None:
    """The newest job this user started for this roadmap (only one can be running at a time), or None."""
    row = (await session.execute(
        text("""select id, kind, status, stage, counts->>'module_id' as module_id, counts->>'concept_id' as concept_id, updated_at
                from jobs where roadmap_id = cast(:rid as uuid) and user_id = cast(:uid as uuid)
                order by created_at desc, id desc limit 1"""),
        {"rid": str(roadmap_id), "uid": user_id})).mappings().first()
    return None if row is None else LatestJob(**row)


async def get_job(session: AsyncSession, job_id: UUID, user_id: str) -> JobStatus | None:
    row = (await session.execute(
        text("""select id, roadmap_id, kind, status, stage, counts, error, created_at, updated_at
                from jobs where id = cast(:id as uuid) and user_id = cast(:uid as uuid)"""),
        {"id": str(job_id), "uid": user_id},
    )).mappings().first()
    if row is None:
        return None
    kind, message = split_error(row["error"])
    return JobStatus(**{**row, "counts": _json(row["counts"]) or {}, "error": message, "error_kind": kind})


# ---------------------------------------------------------------- profile + market

async def save_learner_profile(session: AsyncSession, roadmap_id: UUID, user_id: str, profile: LearnerProfile) -> None:
    """One row per roadmap holding the whole LearnerProfile as jsonb; saving again replaces it."""
    await session.execute(
        text("""insert into learner_profiles (user_id, roadmap_id, profile, weekly_minutes)
                values (cast(:uid as uuid), cast(:rid as uuid), cast(:p as jsonb), :wm)
                on conflict (roadmap_id) do update set profile = excluded.profile,
                                                       weekly_minutes = excluded.weekly_minutes"""),
        {"uid": user_id, "rid": str(roadmap_id), "p": profile.model_dump_json(), "wm": profile.weekly_minutes},
    )


async def save_market_snapshot(session: AsyncSession, snapshot: MarketSnapshot, region: str = DEFAULT_REGION) -> None:
    """Shared cache table: one row per analysis; roadmaps do not reference it."""
    await session.execute(
        text("""insert into market_snapshots (domain, region, weights, sources)
                values (:d, :r, cast(:w as jsonb), cast(:s as jsonb))"""),
        {"d": snapshot.domain, "r": region,
         "w": json.dumps([s.model_dump() for s in snapshot.skills]), "s": json.dumps(snapshot.sources)},
    )


async def load_latest_market_snapshot(session: AsyncSession, domain: str, region: str = DEFAULT_REGION) -> MarketSnapshot | None:
    row = (await session.execute(
        text("""select weights, sources from market_snapshots where domain = :d and region = :r
                order by created_at desc limit 1"""),
        {"d": domain, "r": region},
    )).mappings().first()
    if row is None:
        return None
    return MarketSnapshot(domain=domain, skills=_json(row["weights"]), sources=_json(row["sources"]),
                          verified=bool(_json(row["sources"])))


# ---------------------------------------------------------------- the graph

class RoadmapHasWork(Exception):
    """Rewriting this roadmap's graph would delete prepared modules, videos or ticks."""


async def has_saved_work(session: AsyncSession, roadmap_id: UUID) -> bool:
    """True if planning this roadmap again would destroy something: a built study path, videos or articles attached to a concept, or a ticked
    concept. All of them hang off the concepts, and planning replaces every concept."""
    row = (await session.execute(
        text("""select exists (select 1 from path_steps where roadmap_id = cast(:rid as uuid)
                                                          and (built_at is not null or jsonb_array_length(segments) > 0))
                    or exists (select 1 from progress where roadmap_id = cast(:rid as uuid) and status <> 'not_started')"""),
        {"rid": str(roadmap_id)})).first()
    return bool(row and row[0])


async def _write_graph(
    session: AsyncSession, roadmap_id: UUID, module_titles: list[tuple[str, str]],
    concepts: list[dict[str, Any]], edges: list[Edge], order: list[str],
) -> None:
    """Replace the roadmap's modules, concepts, edges and path steps (children cascade on delete).

    module_titles: [(module_slug, title)] in learning order; concepts carry `module` = module slug.
    Raises RoadmapHasWork instead of replacing a roadmap that already has videos, built paths or ticks, whoever is calling.
    """
    rid = str(roadmap_id)
    if await has_saved_work(session, roadmap_id):
        raise RoadmapHasWork("This roadmap already has prepared modules or ticked concepts; planning it again would delete them.")
    await session.execute(text("delete from modules where roadmap_id = cast(:rid as uuid)"), {"rid": rid})

    module_ids = {slug: uuid4() for slug, _ in module_titles}
    await session.execute(
        text("""insert into modules (id, roadmap_id, title, position)
                values (cast(:id as uuid), cast(:rid as uuid), :title, :pos)"""),
        [{"id": str(module_ids[slug]), "rid": rid, "title": title, "pos": i}
         for i, (slug, title) in enumerate(module_titles, 1)],
    )

    concept_ids = {c["slug"]: uuid4() for c in concepts}
    await session.execute(
        text("""insert into concepts (id, roadmap_id, module_id, slug, title, level, description, why_it_matters,
                                     relates_to_summary, key_terms, interview_questions, est_minutes, market_weight)
                values (cast(:id as uuid), cast(:rid as uuid), cast(:mid as uuid), :slug, :title, :level, :description,
                        :why, :rel, cast(:terms as text[]), cast(:qs as jsonb), :minutes, :weight)"""),
        [{"id": str(concept_ids[c["slug"]]), "rid": rid, "mid": str(module_ids[c["module"]]), "slug": c["slug"],
          "title": c["title"], "level": c["level"], "description": c.get("description", ""),
          "why": c.get("why_it_matters", ""), "rel": c.get("relates_to_summary", ""),
          "terms": c.get("key_terms", []), "qs": json.dumps(c.get("interview_questions", [])),
          "minutes": c["est_minutes"], "weight": c["market_weight"]} for c in concepts],
    )

    unique_edges = {(e.source, e.target, e.kind) for e in edges}   # the table's key forbids repeats
    if unique_edges:
        await session.execute(
            text("""insert into concept_edges (roadmap_id, source_id, target_id, kind)
                    values (cast(:rid as uuid), cast(:s as uuid), cast(:t as uuid), :kind)"""),
            [{"rid": rid, "s": str(concept_ids[s]), "t": str(concept_ids[t]), "kind": k} for s, t, k in sorted(unique_edges)],
        )
    await session.execute(
        text("""insert into path_steps (roadmap_id, position, concept_id)
                values (cast(:rid as uuid), :pos, cast(:cid as uuid))"""),
        [{"rid": rid, "pos": i, "cid": str(concept_ids[slug])} for i, slug in enumerate(order, 1)],
    )


async def save_graph(session: AsyncSession, roadmap_id: UUID, graph: ConceptGraph, order: list[str]) -> None:
    """Save a complete graph and its study order (order = concept slugs, first to last)."""
    await _write_graph(
        session, roadmap_id, [(m.slug, m.title) for m in graph.modules],
        [c.model_dump(mode="json") for c in graph.concepts], graph.edges, order,
    )


async def save_partial(session: AsyncSession, roadmap_id: UUID, progress: ArchitectProgress, order: list[str] | None = None) -> None:
    """Keep finished work after a failure or deadline: the outline plus the details that exist.

    Concepts without details get description '' (the API shows that as "details missing").
    order: the study order, when the planner has its own; otherwise it is worked out here.
    """
    outline = progress.outline
    concepts = []
    for oc in outline.concepts:
        row = oc.model_dump(mode="json", exclude={"summary"})
        detail = progress.details.get(oc.slug)
        row.update(detail.model_dump(mode="json", exclude={"slug"}) if detail else {"description": ""})
        concepts.append(row)
    await _write_graph(
        session, roadmap_id, [(m.slug, m.title) for m in outline.modules], concepts, outline.edges, order or study_order(outline)
    )


@dataclass(frozen=True)
class RoadmapAccess:
    """How a caller relates to one roadmap: its owner, and/or it is the public sample. (Nobody else gets one: see `roadmap_access`.)
    A curated roadmap was written by hand and imported: only the importer changes it."""

    is_owner: bool
    is_sample: bool
    is_curated: bool = False
    is_project: bool = False             # the row that only holds a project added on its own


async def roadmap_access(session: AsyncSession, roadmap_id: UUID, user_id: str | None) -> RoadmapAccess | None:
    """The caller's access to a roadmap, or None when it does not exist OR is someone else's private roadmap (the API answers 404 for both, so a stranger
    cannot tell them apart). The public sample gives access to everybody. `user_id` None = anonymous. A roadmap whose content was deleted has
    no title, and counts as not existing."""
    row = (await session.execute(
        text("""select (user_id = cast(:u as uuid)) as owner, is_sample, origin = 'curated' as curated, origin = 'project' as project from roadmaps
                where id = cast(:r as uuid) and title <> ''"""),
        {"r": str(roadmap_id), "u": user_id})).first()
    if row is None or not (row[0] or row[1]):
        return None
    return RoadmapAccess(is_owner=bool(row[0]), is_sample=bool(row[1]), is_curated=bool(row[2]), is_project=bool(row[3]))


async def roadmap_of_concept(session: AsyncSession, concept_id: UUID) -> UUID | None:
    """The roadmap a concept belongs to (no ownership check: the caller must still call `roadmap_access`)."""
    row = (await session.execute(text("select roadmap_id from concepts where id = cast(:c as uuid)"), {"c": str(concept_id)})).first()
    return None if row is None else row[0]


async def load_roadmap(session: AsyncSession, roadmap_id: UUID, viewer_id: str | None) -> RoadmapView | None:
    """The whole roadmap for its owner or, for the public sample, for anybody (`viewer_id` None = anonymous). None if it does not exist or is
    someone else's. The sample's learner profile (the test intake) is never included, and progress is always the VIEWER's own.
    A curated roadmap is not served here: it needs its own screens (it is large, and its videos carry no scores)."""
    rid = {"rid": str(roadmap_id), "uid": viewer_id}
    head = (await session.execute(
        text("""select id, title, topics, status, is_sample from roadmaps
                where id = cast(:rid as uuid) and (user_id = cast(:uid as uuid) or is_sample) and origin = 'generated' and title <> ''"""), rid)).mappings().first()
    if head is None:
        return None
    profile_row = None if head["is_sample"] else (await session.execute(
        text("select profile from learner_profiles where roadmap_id = cast(:rid as uuid)"), {"rid": rid["rid"]})).first()
    profile_json = _json(profile_row[0]) if profile_row else None
    modules = (await session.execute(
        text("select id, title, position from modules where roadmap_id = cast(:rid as uuid) order by position"), rid)).mappings().all()
    concepts = (await session.execute(
        text("""select id, slug, title, module_id, level, description, why_it_matters, relates_to_summary, key_terms,
                       interview_questions, est_minutes, market_weight, practice
                from concepts where roadmap_id = cast(:rid as uuid) order by slug"""), rid)).mappings().all()
    edges = (await session.execute(
        text("""select s.slug as source, t.slug as target, e.kind
                from concept_edges e join concepts s on s.id = e.source_id join concepts t on t.id = e.target_id
                where e.roadmap_id = cast(:rid as uuid) order by s.slug, t.slug, e.kind"""), rid)).mappings().all()
    steps = (await session.execute(
        text("""select c.slug from path_steps p join concepts c on c.id = p.concept_id
                where p.roadmap_id = cast(:rid as uuid) order by p.position"""), rid)).all()
    latest = None if head["is_sample"] or viewer_id is None else await latest_job(session, roadmap_id, viewer_id)
    return RoadmapView(
        latest_job=latest,
        id=head["id"], title=head["title"], topics=list(head["topics"]), status=head["status"],
        learner_profile=LearnerProfile.model_validate(profile_json) if profile_json else None,
        modules=[ModuleView(**m) for m in modules],
        concepts=[ConceptView(**{**c, "interview_questions": _json(c["interview_questions"]),
                                 "key_terms": list(c["key_terms"]), "practice": _json(c["practice"]) or []}) for c in concepts],
        edges=[EdgeView(**e) for e in edges],
        study_order=[s[0] for s in steps],
        progress=await progress_repo.load_summary(session, roadmap_id, viewer_id),
        is_sample=bool(head["is_sample"]),
    )



# ---------------------------------------------------------------- resume

@dataclass
class ResumeState:
    """What a retry can reuse. Any part may be missing if the job failed early."""

    intake: Intake | None
    profile: LearnerProfile | None
    progress: ArchitectProgress | None
    plan: dict[str, Any] = field(default_factory=dict)    # the area-by-area planner's saved steps; empty = that planner did not start this job


async def load_resume_state(session: AsyncSession, roadmap_id: UUID, user_id: str) -> ResumeState | None:
    """Everything saved for this roadmap that a retry can reuse; None if it is not the user's."""
    rid = {"rid": str(roadmap_id), "uid": user_id}
    head = (await session.execute(
        text("""select intake, outline, plan from roadmaps
                where id = cast(:rid as uuid) and user_id = cast(:uid as uuid) and title <> ''"""), rid)).first()
    if head is None:
        return None
    intake_json, outline_json = _json(head[0]), _json(head[1])
    profile_row = (await session.execute(
        text("select profile from learner_profiles where roadmap_id = cast(:rid as uuid)"), rid)).first()
    profile_json = _json(profile_row[0]) if profile_row else None

    progress = None
    if outline_json:
        rows = (await session.execute(
            text("""select slug, description, why_it_matters, relates_to_summary, key_terms, interview_questions
                    from concepts where roadmap_id = cast(:rid as uuid) and description <> ''"""), rid)).mappings().all()
        details = {slug: ConceptDetail.model_validate(d) for slug, d in outline_json.get("details", {}).items()}
        details |= {
            c["slug"]: ConceptDetail(
                slug=c["slug"], description=c["description"], why_it_matters=c["why_it_matters"] or "-",
                relates_to_summary=c["relates_to_summary"] or "-", key_terms=list(c["key_terms"]),
                interview_questions=_json(c["interview_questions"]))
            for c in rows
        }
        progress = ArchitectProgress(outline=ConceptOutline.model_validate(outline_json), details=details)
    return ResumeState(
        intake=Intake.model_validate(intake_json) if intake_json else None,
        profile=LearnerProfile.model_validate(profile_json) if profile_json else None,
        progress=progress,
        plan=_json(head[2]) or {},
    )


# ---------------------------------------------------------------- resolving

async def create_resolve_job(session: AsyncSession, roadmap_id: UUID, user_id: str, job_id: UUID | None = None,
                             module_id: UUID | None = None) -> UUID:
    """Insert a queued 'resolve_module' job."""
    job_id = job_id or uuid4()
    await session.execute(
        text("""insert into jobs (id, roadmap_id, user_id, kind, status, counts)
                values (cast(:id as uuid), cast(:rid as uuid), cast(:uid as uuid), 'resolve_module', 'queued', cast(:counts as jsonb))"""),
        {"id": str(job_id), "rid": str(roadmap_id), "uid": user_id, "counts": job_target(module_id)})
    return job_id


async def create_build_job(session: AsyncSession, roadmap_id: UUID, user_id: str, job_id: UUID | None = None,
                           module_id: UUID | None = None) -> UUID:
    """Insert a queued 'build_path' job (needs migration 008)."""
    job_id = job_id or uuid4()
    await session.execute(
        text("""insert into jobs (id, roadmap_id, user_id, kind, status, counts)
                values (cast(:id as uuid), cast(:rid as uuid), cast(:uid as uuid), 'build_path', 'queued', cast(:counts as jsonb))"""),
        {"id": str(job_id), "rid": str(roadmap_id), "uid": user_id, "counts": job_target(module_id)})
    return job_id


async def create_fill_job(session: AsyncSession, roadmap_id: UUID, user_id: str, kind: str = "fill_gaps", job_id: UUID | None = None,
                          module_id: UUID | None = None, concept_id: UUID | None = None) -> UUID:
    """Insert a queued 'fill_gaps' (or 'regenerate_node') job (needs migration 009)."""
    job_id = job_id or uuid4()
    await session.execute(
        text("""insert into jobs (id, roadmap_id, user_id, kind, status, counts)
                values (cast(:id as uuid), cast(:rid as uuid), cast(:uid as uuid), :kind, 'queued', cast(:counts as jsonb))"""),
        {"id": str(job_id), "rid": str(roadmap_id), "uid": user_id, "kind": kind, "counts": job_target(module_id, concept_id)})
    return job_id


async def concept_location(session: AsyncSession, concept_id: UUID, user_id: str) -> tuple[UUID, UUID, bool] | None:
    """(roadmap_id, module_id, has_video) of a concept the user owns, or None. `has_video`: the step already has a video segment."""
    row = (await session.execute(
        text("""select c.roadmap_id, c.module_id, (not p.gap) as has_video
                from concepts c join roadmaps r on r.id = c.roadmap_id join path_steps p on p.concept_id = c.id
                where c.id = cast(:c as uuid) and r.user_id = cast(:u as uuid)"""),
        {"c": str(concept_id), "u": user_id})).first()
    return None if row is None else (row[0], row[1], bool(row[2]))


async def module_ids(session: AsyncSession, roadmap_id: str, user_id: str) -> list[str]:
    """The roadmap's modules in study order (empty if the roadmap is not the user's)."""
    rows = await session.execute(
        text("""select m.id from modules m join roadmaps r on r.id = m.roadmap_id
                where r.id = cast(:r as uuid) and r.user_id = cast(:u as uuid) order by m.position"""),
        {"r": roadmap_id, "u": user_id})
    return [str(r[0]) for r in rows]


async def module_progress(session: AsyncSession, roadmap_id: str, module_id: str) -> tuple[int, int, int]:
    """(steps, steps resolved, steps built) for one module: the orchestrator's checkpoint."""
    row = (await session.execute(
        text("""select count(*), count(*) filter (where p.gap or jsonb_array_length(p.segments) > 0),
                       count(*) filter (where p.built_at is not null)
                from path_steps p join concepts c on c.id = p.concept_id
                where p.roadmap_id = cast(:r as uuid) and c.module_id = cast(:m as uuid)"""),
        {"r": roadmap_id, "m": module_id})).one()
    return int(row[0]), int(row[1]), int(row[2])


async def is_reviewed(session: AsyncSession, roadmap_id: str) -> bool:
    row = await session.execute(
        text("select coalesce(jsonb_array_length(review->'rounds'), 0) > 0 from roadmaps where id = cast(:r as uuid)"), {"r": roadmap_id})
    return bool(row.scalar())


async def save_review(session: AsyncSession, roadmap_id: str, record_json: str) -> None:
    await session.execute(text("update roadmaps set review = cast(:v as jsonb) where id = cast(:r as uuid)"), {"v": record_json, "r": roadmap_id})


async def load_review_context(session: AsyncSession, roadmap_id: str, user_id: str) -> tuple[dict | None, list[str]]:
    row = (await session.execute(
        text("""select r.topics, (select profile from learner_profiles lp where lp.roadmap_id = r.id) as profile
                from roadmaps r where r.id = cast(:r as uuid) and r.user_id = cast(:u as uuid)"""),
        {"r": roadmap_id, "u": user_id})).mappings().first()
    if row is None:
        return None, []
    return (_json(row["profile"]) if row["profile"] else None), list(row["topics"])


async def interrupt_unfinished_jobs(session: AsyncSession) -> int:
    """At server start: any job still 'queued' or 'running' lost its process (jobs live in this process's memory). Mark them 'needs_key':
    the learner's key is never stored, so continuing means sending the same request again with the key. Returns how many were marked."""
    result = await session.execute(
        text("""update jobs set status = 'needs_key', error = :e where status in ('queued', 'running')"""),
        {"e": format_error("interrupted", "The server restarted while this job was running. Send the same request again with your key: finished work is kept and skipped.")})
    return result.rowcount or 0


# A step copied from a subject core (db/core_repo.py) or written from the learner's own chat (db/pack_repo.py) holds only a marker in `segments`:
# it is prepared, so no job searches for it again, and no job reads its text into a model request.
def prepared_sql(alias: str = "p") -> str:
    return (f"({alias}.segments @> jsonb_build_array(jsonb_build_object('kind', 'core'))"
            f" or {alias}.segments @> jsonb_build_array(jsonb_build_object('kind', 'pack')))")


PREPARED_ALREADY = "This is already prepared."


async def is_prepared_by_core(session: AsyncSession, *, module_id: UUID | None = None, concept_id: UUID | None = None) -> bool:
    """Whether no job may work on this module (or concept): it came ready from a subject core, or it belongs to a planned subject whose notes
    and videos the learner's own chat writes."""
    row = (await session.execute(
        text(f"""select 1 from concepts c
                 join modules m on m.id = c.module_id join roadmaps r on r.id = c.roadmap_id
                 left join roadmap_stages s on s.roadmap_id = c.roadmap_id and s.slug = m.stage_slug
                 left join path_steps p on p.concept_id = c.id
                 where (c.module_id = cast(:m as uuid) or c.id = cast(:c as uuid))
                       and ({prepared_sql()} or (r.analysis->>'writer' = 'chat' and jsonb_exists(s.plan, 'outline'))) limit 1"""),
        {"m": str(module_id) if module_id else None, "c": str(concept_id) if concept_id else None})).first()
    return row is not None


async def module_exists(session: AsyncSession, roadmap_id: UUID, user_id: str, module_id: UUID) -> bool:
    row = (await session.execute(
        text("""select 1 from modules m join roadmaps r on r.id = m.roadmap_id
                where m.id = cast(:m as uuid) and r.id = cast(:r as uuid) and r.user_id = cast(:u as uuid)"""),
        {"m": str(module_id), "r": str(roadmap_id), "u": user_id})).first()
    return row is not None


async def load_module_rows(session: AsyncSession, roadmap_id: str, user_id: str, module_id: str) -> dict | None:
    """Raw rows for resolving one module: the roadmap's topics, intake and the module's concepts (None if not the user's)."""
    head = (await session.execute(
        text("""select r.topics, r.intake from roadmaps r join modules m on m.roadmap_id = r.id
                where r.id = cast(:r as uuid) and r.user_id = cast(:u as uuid) and m.id = cast(:m as uuid)"""),
        {"r": roadmap_id, "u": user_id, "m": module_id})).mappings().first()
    if head is None:
        return None
    concepts = (await session.execute(
        text(f"""select id, slug, title, level, description, why_it_matters, relates_to_summary, key_terms, est_minutes
                 from concepts c where roadmap_id = cast(:r as uuid) and module_id = cast(:m as uuid)
                   and not exists (select 1 from path_steps p where p.concept_id = c.id and {prepared_sql()}) order by slug"""),
        {"r": roadmap_id, "m": module_id})).mappings().all()
    return {"topics": list(head["topics"]), "intake": _json(head["intake"]) or {}, "concepts": [dict(c) for c in concepts]}


async def load_plan_rows(session: AsyncSession, roadmap_id: str, user_id: str) -> list[dict]:
    """Every concept of the user's roadmap in module order, with whether its step is built and whether it has a video."""
    rows = await session.execute(
        text(f"""select m.id as module_id, c.id, c.slug, c.title, c.level, c.description, c.why_it_matters, c.relates_to_summary, c.key_terms,
                       c.est_minutes, (p.built_at is not null) as built,
                       coalesce((not p.gap and jsonb_array_length(p.segments) > 0) or {prepared_sql()}, false) as has_video
                from roadmaps r join modules m on m.roadmap_id = r.id join concepts c on c.module_id = m.id
                     left join path_steps p on p.concept_id = c.id
                where r.id = cast(:r as uuid) and r.user_id = cast(:u as uuid)
                order by m.position, c.slug"""),
        {"r": roadmap_id, "u": user_id})
    return [dict(r) for r in rows.mappings().all()]


async def transcripts_fetched_today(session: AsyncSession, user_id: str) -> int:
    """Transcripts this user's jobs fetched today, for the per-user daily cap. Counts every kind of job that fetches them: the SQL is in quota_repo."""
    return await quota_repo.transcripts_fetched_today(session, user_id)


async def gap_concept_ids(session: AsyncSession, roadmap_id: str, module_id: str, include_filled: bool = False) -> set[str]:
    """Concepts of a module with no video segment. Unless `include_filled`, only those the gap filler has not given a fallback yet."""
    rows = await session.execute(
        text(f"""select p.concept_id from path_steps p join concepts c on c.id = p.concept_id
                 where p.roadmap_id = cast(:r as uuid) and c.module_id = cast(:m as uuid) and p.gap
                   and (:filled or jsonb_array_length(p.segments) = 0) and not {prepared_sql()}"""),
        {"r": roadmap_id, "m": module_id, "filled": include_filled})
    return {str(r[0]) for r in rows}


async def save_path_fallback(session: AsyncSession, roadmap_id: str, concept_id: str, items: list[dict]) -> None:
    """Store article/note fallback items on a step that has no video. The step stays a gap: gap means 'no video'."""
    await session.execute(
        text("""update path_steps set segments = cast(:s as jsonb), gap = true
                where roadmap_id = cast(:r as uuid) and concept_id = cast(:c as uuid)"""),
        {"s": json.dumps(items), "r": roadmap_id, "c": concept_id})


async def save_path_segments(session: AsyncSession, roadmap_id: str, concept_id: str, segments: list[dict]) -> None:
    """Write a concept's segments onto its path step; no segments = gap (the UI shows a gap, not a bad match)."""
    await session.execute(
        text("""update path_steps set segments = cast(:s as jsonb), gap = :gap
                where roadmap_id = cast(:r as uuid) and concept_id = cast(:c as uuid)"""),
        {"s": json.dumps(segments), "gap": not segments, "r": roadmap_id, "c": concept_id})
