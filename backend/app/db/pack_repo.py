"""
pack_repo.py - the database side of the prompt pack: the topics of the planned subjects, and saving the content of the good ones.

Why this file exists:
- A pack fills the same columns the model or a prepared subject would: a topic's notes, questions and practice on `concepts`, and its videos and
  page on its study step. No table or column is new.
- A written step carries the marker {"kind": "pack"} in `segments`. That marks it as prepared (db/repo.py), so no job searches for it and its
  text is never put into a model request.

Things a beginner may find surprising:
- A second upload REPLACES what a topic holds. Ticks are rows of `progress` keyed by the concept, which keeps its id, so they stay.
- The daily limits need no new table: each upload adds 1 to a number on the roadmap's own job row ("pack_uploads:<day>", and "pack_youtube:<day>"
  when YouTube is asked). Job rows are never deleted and keep their numbers when a roadmap is erased, so deleting does not reset a limit.
- No function here commits: the caller puts each action in one transaction.
"""
import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms.pack import Content, Topic
from app.db import quota_repo

MARKER = json.dumps([{"kind": "pack"}])


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def load_topics(session: AsyncSession, roadmap_id: UUID) -> dict[str, list[Topic]]:
    """{stage: its topics in study order} for every subject that was planned (a prepared one has its content already)."""
    r = {"r": str(roadmap_id)}
    rows = (await session.execute(
        text("""select c.id, c.slug, c.title, c.level, c.priority, c.description <> '' as written, c.seen_in, m.stage_slug, p.chosen_segments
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
            written=row["written"], needs=needs.get(str(row["id"]), []), notes=_json(row["seen_in"]) or [],
            videos=[v for v in _json(row["chosen_segments"]) or [] if v.get("kind") == "curated_video"]))
    return out


async def lock_day(session: AsyncSession, user_id: str) -> None:
    """Held until the transaction ends, so that "count, then add one" cannot be passed twice: this learner's lock, then the site's."""
    await quota_repo.lock_user(session, user_id)
    await session.execute(text("select pg_advisory_xact_lock(hashtext('pack:youtube'))"))


# today's two keys on `jobs.counts`; the day is the database's, like every other quota
_TODAY = """with k as (select 'pack_uploads:' || to_char(now() at time zone 'utc', 'YYYY-MM-DD') as up,
                          'pack_youtube:' || to_char(now() at time zone 'utc', 'YYYY-MM-DD') as yt)"""


async def used_today(session: AsyncSession, user_id: str) -> tuple[int, int]:
    """(answers this learner had checked today, YouTube checks all learners' answers made today)."""
    row = (await session.execute(
        text(f"""{_TODAY}
                 select (select coalesce(sum((j.counts->>k.up)::int), 0) from jobs j, k
                          where j.user_id = cast(:u as uuid) and jsonb_exists(j.counts, k.up)),
                        (select coalesce(sum((j.counts->>k.yt)::int), 0) from jobs j, k where jsonb_exists(j.counts, k.yt))"""),
        {"u": user_id})).one()
    return int(row[0]), int(row[1])


async def count_upload(session: AsyncSession, roadmap_id: UUID, user_id: str, youtube_checks: int) -> bool:
    """Add one upload (and its YouTube checks) to a job row of this roadmap, a finished one if there is one. False if it has none."""
    row = await session.execute(
        text(f"""{_TODAY}
                 update jobs set counts = jobs.counts || jsonb_build_object(
                        k.up, coalesce((jobs.counts->>k.up)::int, 0) + 1, k.yt, coalesce((jobs.counts->>k.yt)::int, 0) + :n)
                 from k
                 where jobs.id = (select id from jobs where roadmap_id = cast(:r as uuid) and user_id = cast(:u as uuid)
                                  order by status in ('queued', 'running'), created_at desc limit 1)
                 returning jobs.id"""),
        {"r": str(roadmap_id), "u": user_id, "n": youtube_checks})
    return row.first() is not None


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
