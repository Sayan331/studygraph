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
- Resuming a failed job needs the outline back, but 001 stores neither module slugs nor the outline's
  one-line concept summaries. `save_partial` therefore keeps the summary of a concept WITHOUT details in its
  `relates_to_summary` column (description '' marks "details missing"), and `load_resume_state` rebuilds
  the outline with module slugs `module-<position>` and, for finished concepts, the first sentence of
  the description as the summary. The outline is context for the details prompt, so this is enough.
- The learner's LLM key never reaches this file.
- The market snapshot goes to the shared `market_snapshots` table (one row per analysis, not tied to a
  roadmap); a roadmap does not point at it.
"""
import json
import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.architect import ArchitectProgress, study_order
from app.schemas.graph import (
    ConceptDetail, ConceptGraph, ConceptOutline, Edge, MarketSnapshot, Module, OutlineConcept,
)
from app.schemas.jobs import JobStatus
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
        {"id": str(roadmap_id), "uid": user_id, "title": ", ".join(intake.topics)[:200],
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


async def has_active_job(session: AsyncSession, roadmap_id: UUID) -> bool:
    """True while a job of this roadmap is queued or running (a retry would run twice at once)."""
    row = (await session.execute(
        text("select 1 from jobs where roadmap_id = cast(:rid as uuid) and status in ('queued', 'running') limit 1"),
        {"rid": str(roadmap_id)})).first()
    return row is not None


async def set_roadmap_status(session: AsyncSession, roadmap_id: UUID, status: str) -> None:
    await session.execute(
        text("update roadmaps set status = :s where id = cast(:id as uuid)"), {"s": status, "id": str(roadmap_id)}
    )


async def update_job(
    session: AsyncSession, job_id: UUID, *, status: str = _UNSET, stage: str | None = _UNSET,
    counts: dict[str, int] = _UNSET, error: str | None = _UNSET,
) -> None:
    """Change only the fields that are given (updated_at is kept current by a trigger)."""
    sets, params = [], {"id": str(job_id)}
    if status is not _UNSET:
        sets.append("status = :status"); params["status"] = status
    if stage is not _UNSET:
        sets.append("stage = :stage"); params["stage"] = stage
    if counts is not _UNSET:
        sets.append("counts = cast(:counts as jsonb)"); params["counts"] = json.dumps(counts)
    if error is not _UNSET:
        sets.append("error = :error"); params["error"] = error
    if sets:
        await session.execute(text(f"update jobs set {', '.join(sets)} where id = cast(:id as uuid)"), params)


def format_error(kind: str, message: str) -> str:
    return f"{kind}: {message}"[:1000]


def split_error(error: str | None) -> tuple[str | None, str | None]:
    """'timeout: The model did not answer' -> ('timeout', 'The model did not answer')."""
    if not error:
        return None, None
    kind, sep, message = error.partition(": ")
    return (kind, message) if sep and kind.replace("_", "").isalnum() else ("other", error)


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

async def _write_graph(
    session: AsyncSession, roadmap_id: UUID, module_titles: list[tuple[str, str]],
    concepts: list[dict[str, Any]], edges: list[Edge], order: list[str],
) -> None:
    """Replace the roadmap's modules, concepts, edges and path steps (children cascade on delete).

    module_titles: [(module_slug, title)] in learning order; concepts carry `module` = module slug.
    """
    rid = str(roadmap_id)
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


async def save_partial(session: AsyncSession, roadmap_id: UUID, progress: ArchitectProgress) -> None:
    """Keep finished work after a failure or deadline: the outline plus the details that exist.

    Concepts without details get description '' (the API shows that as "details missing") and keep the
    outline's one-line summary in relates_to_summary, so the outline can be rebuilt on resume.
    """
    outline = progress.outline
    concepts = []
    for oc in outline.concepts:
        row = oc.model_dump(mode="json", exclude={"summary"})
        detail = progress.details.get(oc.slug)
        row.update(
            detail.model_dump(mode="json", exclude={"slug"}) if detail
            else {"description": "", "relates_to_summary": oc.summary}   # see the module docstring
        )
        concepts.append(row)
    await _write_graph(
        session, roadmap_id, [(m.slug, m.title) for m in outline.modules], concepts, outline.edges, study_order(outline)
    )


async def load_roadmap(session: AsyncSession, roadmap_id: UUID, user_id: str) -> RoadmapView | None:
    """The whole roadmap for its owner, or None if it does not exist (or is someone else's)."""
    rid = {"rid": str(roadmap_id), "uid": user_id}
    head = (await session.execute(
        text("""select id, title, topics, status from roadmaps
                where id = cast(:rid as uuid) and user_id = cast(:uid as uuid)"""), rid)).mappings().first()
    if head is None:
        return None
    profile_row = (await session.execute(
        text("select profile from learner_profiles where roadmap_id = cast(:rid as uuid)"), rid)).first()
    profile_json = _json(profile_row[0]) if profile_row else None
    modules = (await session.execute(
        text("select id, title, position from modules where roadmap_id = cast(:rid as uuid) order by position"), rid)).mappings().all()
    concepts = (await session.execute(
        text("""select id, slug, title, module_id, level, description, why_it_matters, relates_to_summary, key_terms,
                       interview_questions, est_minutes, market_weight
                from concepts where roadmap_id = cast(:rid as uuid) order by slug"""), rid)).mappings().all()
    edges = (await session.execute(
        text("""select s.slug as source, t.slug as target, e.kind
                from concept_edges e join concepts s on s.id = e.source_id join concepts t on t.id = e.target_id
                where e.roadmap_id = cast(:rid as uuid) order by s.slug, t.slug, e.kind"""), rid)).mappings().all()
    steps = (await session.execute(
        text("""select c.slug from path_steps p join concepts c on c.id = p.concept_id
                where p.roadmap_id = cast(:rid as uuid) order by p.position"""), rid)).all()
    return RoadmapView(
        id=head["id"], title=head["title"], topics=list(head["topics"]), status=head["status"],
        learner_profile=LearnerProfile.model_validate(profile_json) if profile_json else None,
        modules=[ModuleView(**m) for m in modules],
        concepts=[ConceptView(**{**c, "interview_questions": _json(c["interview_questions"]),
                                 "key_terms": list(c["key_terms"])}) for c in concepts],
        edges=[EdgeView(**e) for e in edges],
        study_order=[s[0] for s in steps],
    )



# ---------------------------------------------------------------- resume

@dataclass
class ResumeState:
    """What a retry can reuse. Any part may be missing if the job failed early."""

    intake: Intake | None
    profile: LearnerProfile | None
    progress: ArchitectProgress | None


def first_sentence(text_: str, limit: int = 300) -> str:
    """The outline's `summary` for a finished concept: the first sentence of its description."""
    sentence = re.split(r"(?<=[.!?])\s", text_.strip(), maxsplit=1)[0]
    return (sentence if len(sentence) <= limit else sentence[: limit - 1].rstrip() + "…") or "Concept"


async def load_resume_state(session: AsyncSession, roadmap_id: UUID, user_id: str) -> ResumeState | None:
    """Everything saved for this roadmap that a retry can reuse; None if it is not the user's."""
    rid = {"rid": str(roadmap_id), "uid": user_id}
    head = (await session.execute(
        text("select intake from roadmaps where id = cast(:rid as uuid) and user_id = cast(:uid as uuid)"), rid)
    ).first()
    if head is None:
        return None
    intake_json = _json(head[0])
    profile_row = (await session.execute(
        text("select profile from learner_profiles where roadmap_id = cast(:rid as uuid)"), rid)).first()
    profile_json = _json(profile_row[0]) if profile_row else None

    modules = (await session.execute(
        text("select id, title, position from modules where roadmap_id = cast(:rid as uuid) order by position"), rid)
    ).mappings().all()
    progress = None
    if modules:
        slug_of = {m["id"]: f"module-{m['position']}" for m in modules}
        rows = (await session.execute(
            text("""select slug, title, module_id, level, description, why_it_matters, relates_to_summary, key_terms,
                           interview_questions, est_minutes, market_weight
                    from concepts where roadmap_id = cast(:rid as uuid) order by slug"""), rid)).mappings().all()
        edges = (await session.execute(
            text("""select s.slug as source, t.slug as target, e.kind
                    from concept_edges e join concepts s on s.id = e.source_id join concepts t on t.id = e.target_id
                    where e.roadmap_id = cast(:rid as uuid)"""), rid)).mappings().all()
        outline = ConceptOutline(
            modules=[Module(slug=slug_of[m["id"]], title=m["title"]) for m in modules],
            concepts=[OutlineConcept(
                slug=c["slug"], title=c["title"], module=slug_of[c["module_id"]], level=c["level"],
                summary=(first_sentence(c["description"]) if c["description"] else c["relates_to_summary"] or c["title"]),
                est_minutes=c["est_minutes"] or 30, market_weight=c["market_weight"]) for c in rows],
            edges=[Edge(**e) for e in edges],
        )
        details = {
            c["slug"]: ConceptDetail(
                slug=c["slug"], description=c["description"], why_it_matters=c["why_it_matters"] or "-",
                relates_to_summary=c["relates_to_summary"] or "-", key_terms=list(c["key_terms"]),
                interview_questions=_json(c["interview_questions"]))
            for c in rows if c["description"]
        }
        progress = ArchitectProgress(outline=outline, details=details)
    return ResumeState(
        intake=Intake.model_validate(intake_json) if intake_json else None,
        profile=LearnerProfile.model_validate(profile_json) if profile_json else None,
        progress=progress,
    )
