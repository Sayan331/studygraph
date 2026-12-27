"""
pack_repo.py - the database side of the prompt pack: the topics of the planned subjects, and saving the content of the good ones.

Why this file exists:
- A pack fills the same columns the model or a prepared subject would: a topic's notes, questions and practice on `concepts`, and its videos and
  page on its study step. No table or column is new.
- A written step carries the marker {"kind": "pack"} in `segments`. That marks it as prepared (db/repo.py), so no job searches for it and its
  text is never put into a model request.

Things a beginner may find surprising:
- A second upload REPLACES what a topic holds. Ticks are rows of `progress` keyed by the concept, which keeps its id, so they stay.
- No function here commits: the caller puts each action in one transaction.
"""
import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms.pack import Content, Topic

MARKER = json.dumps([{"kind": "pack"}])


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def load_topics(session: AsyncSession, roadmap_id: UUID) -> dict[str, list[Topic]]:
    """{stage: its topics in study order} for every subject that was planned (a prepared one has its content already)."""
    r = {"r": str(roadmap_id)}
    rows = (await session.execute(
        text("""select c.id, c.slug, c.title, c.level, c.priority, c.description <> '' as written, c.seen_in, m.stage_slug
                from concepts c join modules m on m.id = c.module_id
                join roadmap_stages s on s.roadmap_id = c.roadmap_id and s.slug = m.stage_slug
                left join path_steps p on p.concept_id = c.id and p.roadmap_id = c.roadmap_id
                where c.roadmap_id = cast(:r as uuid) and c.removed_at is null and s.state = 'ready' and jsonb_exists(s.plan, 'outline')
                order by s.position, p.position nulls last, c.slug"""), r)).mappings().all()
    needs: dict[str, list[tuple[str, str]]] = {}
    for edge in (await session.execute(
            text("""select e.target_id, s.slug, s.title from concept_edges e join concepts s on s.id = e.source_id
                    left join path_steps p on p.concept_id = s.id and p.roadmap_id = e.roadmap_id
                    where e.roadmap_id = cast(:r as uuid) and e.kind = 'prerequisite' and s.removed_at is null
                    order by p.position nulls last, s.slug"""), r)).mappings():
        needs.setdefault(str(edge["target_id"]), []).append((edge["slug"], edge["title"]))
    out: dict[str, list[Topic]] = {}
    for row in rows:
        out.setdefault(row["stage_slug"], []).append(Topic(
            id=row["slug"], concept_id=str(row["id"]), title=row["title"], level=row["level"], priority=row["priority"] or "good",
            written=row["written"], needs=needs.get(str(row["id"]), []), notes=_json(row["seen_in"]) or []))
    return out


async def lock_roadmap(session: AsyncSession, roadmap_id: UUID, user_id: str) -> bool:
    """Hold the roadmap's row until the transaction ends, so that a delete or a second upload waits. False if it is gone."""
    row = await session.execute(
        text("select 1 from roadmaps where id = cast(:r as uuid) and user_id = cast(:u as uuid) and title <> '' and not is_sample for update"),
        {"r": str(roadmap_id), "u": user_id})
    return row.first() is not None


async def save_topic(session: AsyncSession, roadmap_id: UUID, concept_id: str, content: Content) -> None:
    ids = {"r": str(roadmap_id), "c": concept_id}
    await session.execute(
        text("""update concepts set description = :description, why_it_matters = :why, relates_to_summary = '', key_terms = cast('{}' as text[]),
                       interview_questions = cast(:qs as jsonb), practice = cast(:practice as jsonb)
                where id = cast(:c as uuid) and roadmap_id = cast(:r as uuid)"""),
        {**ids, "description": content.description, "why": content.why, "qs": json.dumps(content.questions, ensure_ascii=False),
         "practice": json.dumps(content.practice, ensure_ascii=False)})
    await session.execute(
        text("""update path_steps set segments = cast(:marker as jsonb), chosen_segments = cast(:shown as jsonb), gap = :gap, why_next = '',
                       built_at = now()
                where concept_id = cast(:c as uuid) and roadmap_id = cast(:r as uuid)"""),
        {**ids, "marker": MARKER, "shown": json.dumps(content.shown, ensure_ascii=False), "gap": content.gap})
