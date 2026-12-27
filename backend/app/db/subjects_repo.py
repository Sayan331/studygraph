"""
subjects_repo.py - the database side of the subject form: keep what was chosen, read it back, and write the personal part of a prepared subject.

Why this file exists:
- What the learner chose lives in `roadmaps.analysis`; each built prepared subject is a row of `roadmap_stages`, whose `plan.personal` says
  whether the personal part is waiting, done or failed. Both tables and columns already exist (migration 014); nothing new is added.
- The personal part is written in ONE transaction, so a failure leaves the copied subject exactly as it was.

Things a beginner may find surprising:
- Path positions must be unique, so re-ordering is done twice: first to negative numbers, then to the new ones.
- No function here commits: the caller puts each action in one transaction.
"""
import json
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms import personal
from app.schemas.subjects import ExtraNote

EXTRAS_MODULE = "for-you"
EXTRAS_TITLE = "For your job and projects"
EXTRA_MINUTES = 30


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def save_analysis(session: AsyncSession, roadmap_id: UUID, analysis: dict) -> None:
    await session.execute(text("update roadmaps set analysis = cast(:a as jsonb) where id = cast(:r as uuid)"),
                          {"a": json.dumps(analysis, ensure_ascii=False), "r": str(roadmap_id)})


async def set_intake(session: AsyncSession, roadmap_id: UUID, intake_json: str) -> None:
    """A copied subject has only its name as intake; the form's goal, hours and date belong there too."""
    await session.execute(text("update roadmaps set intake = cast(:i as jsonb) where id = cast(:r as uuid)"),
                          {"i": intake_json, "r": str(roadmap_id)})


async def create_job(session: AsyncSession, roadmap_id: UUID, user_id: str) -> UUID:
    job_id = uuid4()
    await session.execute(
        text("""insert into jobs (id, roadmap_id, user_id, kind, status)
                values (cast(:id as uuid), cast(:r as uuid), cast(:u as uuid), 'build_stages', 'queued')"""),
        {"id": str(job_id), "r": str(roadmap_id), "u": user_id})
    return job_id


async def load_built(session: AsyncSession, roadmap_id: UUID, user_id: str) -> dict | None:
    """The learner's own roadmap made with the subject form: {analysis, intake, plan, status, stages, job (the newest build)}. None if it is
    not theirs, is deleted, or was not made with the form (`analysis` is empty)."""
    rid = {"r": str(roadmap_id), "u": user_id}
    row = (await session.execute(
        text("""select analysis, intake, plan, status from roadmaps where id = cast(:r as uuid) and user_id = cast(:u as uuid) and title <> ''
                and not is_sample and origin = 'generated'"""), rid)).mappings().first()
    analysis = _json(row["analysis"]) if row else None
    if not analysis:
        return None
    stages = [{**s, "plan": _json(s["plan"]) or {}} for s in (await session.execute(
        text("select slug, title, plan, state, level, basic from roadmap_stages where roadmap_id = cast(:r as uuid) order by position"),
        rid)).mappings()]
    job = (await session.execute(
        text("""select id, status, error from jobs where roadmap_id = cast(:r as uuid) and user_id = cast(:u as uuid) and kind = 'build_stages'
                order by created_at desc, id desc limit 1"""), rid)).mappings().first()
    return {"analysis": analysis, "intake": _json(row["intake"]) or {}, "plan": _json(row["plan"]) or {}, "status": row["status"],
            "stages": stages, "job": dict(job) if job else None}


async def set_personal(session: AsyncSession, roadmap_id: UUID, stage: str, state: dict) -> None:
    await session.execute(
        text("""update roadmap_stages set plan = jsonb_set(coalesce(plan, '{}'::jsonb), '{personal}', cast(:p as jsonb))
                where roadmap_id = cast(:r as uuid) and slug = :s"""),
        {"p": json.dumps(state), "r": str(roadmap_id), "s": stage})


async def topics(session: AsyncSession, roadmap_id: UUID, stage: str) -> list[dict]:
    """The concepts of one prepared stage that are its own (not the added ones), in study order: {id, slug (without the subject), title}."""
    rows = (await session.execute(
        text("""select c.id, c.slug, c.title from concepts c
                join modules m on m.id = c.module_id
                left join path_steps p on p.concept_id = c.id and p.roadmap_id = c.roadmap_id
                where c.roadmap_id = cast(:r as uuid) and m.stage_slug = :s and m.slug <> :extra and c.removed_at is null
                order by p.position nulls last, c.slug"""),
        {"r": str(roadmap_id), "s": stage, "extra": f"{stage}.{EXTRAS_MODULE}"})).mappings().all()
    return [{"id": r["id"], "slug": r["slug"].removeprefix(f"{stage}."), "title": r["title"]} for r in rows]


async def add_note(session: AsyncSession, concept_id: UUID, note: dict) -> None:
    """One reason on a concept (`concepts.seen_in`); the same kind twice is written once."""
    await session.execute(
        text("""update concepts set seen_in = seen_in || cast(:n as jsonb) where id = cast(:c as uuid)
                and not seen_in @> cast(:probe as jsonb)"""),
        {"n": json.dumps([note], ensure_ascii=False), "c": str(concept_id), "probe": json.dumps([{"kind": note["kind"]}])})


async def apply_personal(session: AsyncSession, roadmap_id: UUID, stage: str, checked: personal.Checked,
                         notes: dict[str, ExtraNote]) -> tuple[int, int]:
    """Mark the raised topics, add the extra ones in their own module, and re-order the path. Returns (raised, added)."""
    r = {"r": str(roadmap_id)}
    own = {t["slug"]: t["id"] for t in await topics(session, roadmap_id, stage)}
    raised = {slug: why for slug, why in checked.raised.items() if slug in own}
    for slug, why in raised.items():
        await session.execute(text("update concepts set priority = 'must', interview_first = true where id = cast(:c as uuid)"),
                              {"c": str(own[slug])})
        await add_note(session, own[slug], why.note("raised"))

    added: dict[str, UUID] = {}
    if checked.added:
        position = (await session.execute(text("select coalesce(max(position), 0) from modules where roadmap_id = cast(:r as uuid)"), r)).scalar()
        module_id = (await session.execute(
            text("""insert into modules (roadmap_id, slug, title, stage_slug, position, resolved)
                    values (cast(:r as uuid), :slug, :title, :stage, :position, false) returning id"""),
            {**r, "slug": f"{stage}.{EXTRAS_MODULE}", "title": EXTRAS_TITLE, "stage": stage, "position": position + 1})).scalar()
        for i, extra in enumerate(checked.added, 1):
            note = notes.get(extra.title) or ExtraNote(title=extra.title)
            slug = f"{stage}.you-{i}"
            added[slug] = (await session.execute(
                text("""insert into concepts (roadmap_id, module_id, slug, title, level, description, why_it_matters, relates_to_summary,
                                              interview_questions, est_minutes, market_weight, priority, interview_first, seen_in)
                        values (cast(:r as uuid), cast(:m as uuid), :slug, :title, :level, :description, :why, :rel, cast(:qs as jsonb),
                                :minutes, 1.0, 'must', true, cast(:seen as jsonb)) returning id"""),
                {**r, "m": str(module_id), "slug": slug, "title": extra.title, "level": extra.level,
                 "description": note.description[:1500], "why": note.why_it_matters[:600], "rel": note.relates_to[:600],
                 "qs": json.dumps([q.model_dump(mode="json") for q in note.questions[:3]], ensure_ascii=False), "minutes": EXTRA_MINUTES,
                 "seen": json.dumps([extra.why.note("extra")], ensure_ascii=False)})).scalar()
            for before in extra.needs:
                if before in own:
                    await session.execute(
                        text("""insert into concept_edges (roadmap_id, source_id, target_id, kind)
                                values (cast(:r as uuid), cast(:s as uuid), cast(:t as uuid), 'prerequisite') on conflict do nothing"""),
                        {**r, "s": str(own[before]), "t": str(added[slug])})
    await _reorder(session, roadmap_id, {str(own[slug]) for slug in raised}, [str(i) for i in added.values()])
    return len(raised), len(added)


async def _reorder(session: AsyncSession, roadmap_id: UUID, raised: set[str], new: list[str]) -> None:
    """Raised topics (and what they need) move as early as the links allow; added topics go last, as unbuilt steps of their module."""
    r = {"r": str(roadmap_id)}
    order = [str(row[0]) for row in await session.execute(
        text("select concept_id from path_steps where roadmap_id = cast(:r as uuid) order by position"), r)]
    edges = [(str(s), str(t)) for s, t in await session.execute(
        text("select source_id, target_id from concept_edges where roadmap_id = cast(:r as uuid) and kind = 'prerequisite'"), r)]
    final = personal.study_order(order, edges, raised) + new
    await session.execute(text("update path_steps set position = -position where roadmap_id = cast(:r as uuid)"), r)
    for position, concept_id in enumerate(final, 1):
        if concept_id in new:
            await session.execute(
                text("insert into path_steps (roadmap_id, position, concept_id) values (cast(:r as uuid), :p, cast(:c as uuid))"),
                {**r, "p": position, "c": concept_id})
        else:
            await session.execute(
                text("update path_steps set position = :p where roadmap_id = cast(:r as uuid) and concept_id = cast(:c as uuid)"),
                {**r, "p": position, "c": concept_id})


async def notes_of(session: AsyncSession, roadmap_id: UUID) -> tuple[dict[str, list[dict]], list[str], UUID | None]:
    """(why concepts were raised, added or marked known; the concepts copied from a prepared subject; the module of added topics)."""
    r = {"r": str(roadmap_id)}
    notes = {str(row[0]): _json(row[1]) for row in await session.execute(
        text("select id, seen_in from concepts where roadmap_id = cast(:r as uuid) and seen_in <> '[]'::jsonb"), r)}
    prepared = [str(row[0]) for row in await session.execute(
        text("""select concept_id from path_steps where roadmap_id = cast(:r as uuid)
                and segments @> jsonb_build_array(jsonb_build_object('kind', 'core'))"""), r)]
    module = (await session.execute(
        text("select id from modules where roadmap_id = cast(:r as uuid) and slug like :s order by position limit 1"),
        {**r, "s": f"%.{EXTRAS_MODULE}"})).scalar()
    return notes, prepared, module
