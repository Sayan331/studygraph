"""
project_repo.py - reading and saving projects and their questions (needs migration 014).

Why this file exists:
- A project lives under a row of `roadmaps`, so deleting, the daily limits and the job system work for it as they do for a roadmap. A project
  added on its own gets its own such row (`origin` = 'project'), which is never shown as a roadmap.
- Every read joins that row and leaves out a deleted one (empty title), and every function that a route uses takes the caller's id.
- No table holds a project's files: only the findings with short quotes, and which files were read.

No function here commits: the caller decides the transaction.
"""
import json
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.jobs import LatestJob
from app.schemas.projects import ProjectFindings

_LIVE = "from projects p join roadmaps r on r.id = p.roadmap_id and r.title <> ''"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def count_standalone(session: AsyncSession, user_id: str) -> int:
    """Projects added on their own that the learner still has: what the cap counts."""
    row = await session.execute(text(f"select count(*) {_LIVE} where p.user_id = cast(:u as uuid) and r.origin = 'project'"), {"u": user_id})
    return int(row.scalar())


async def create_project(session: AsyncSession, user_id: str, *, kind: str, name: str, repo_url: str | None, my_part: str,
                         answers: dict[str, str]) -> tuple[UUID, UUID]:
    """A new project in its own container row. Returns (project_id, roadmap_id)."""
    project_id, roadmap_id = uuid4(), uuid4()
    await session.execute(
        text("""insert into roadmaps (id, user_id, title, topics, status, origin)
                values (cast(:id as uuid), cast(:u as uuid), :title, '{}', 'draft', 'project')"""),
        {"id": str(roadmap_id), "u": user_id, "title": name})
    await session.execute(
        text("""insert into projects (id, roadmap_id, user_id, kind, name, repo_url, my_part, answers)
                values (cast(:id as uuid), cast(:r as uuid), cast(:u as uuid), :kind, :name, :url, :part, cast(:answers as jsonb))"""),
        {"id": str(project_id), "r": str(roadmap_id), "u": user_id, "kind": kind, "name": name, "url": repo_url, "part": my_part,
         "answers": json.dumps(answers)})
    return project_id, roadmap_id


async def create_job(session: AsyncSession, roadmap_id: UUID, user_id: str, project_id: UUID) -> UUID:
    job_id = uuid4()
    await session.execute(
        text("""insert into jobs (id, roadmap_id, user_id, kind, status, counts)
                values (cast(:id as uuid), cast(:r as uuid), cast(:u as uuid), 'project_questions', 'queued', cast(:c as jsonb))"""),
        {"id": str(job_id), "r": str(roadmap_id), "u": user_id, "c": json.dumps({"project_id": str(project_id)})})
    return job_id


async def load(session: AsyncSession, project_id: UUID, user_id: str) -> dict | None:
    """One project of this learner, or None (not theirs, not there, or deleted)."""
    row = (await session.execute(
        text(f"""select p.id, p.roadmap_id, p.kind, p.name, p.repo_url, p.commit_sha, p.my_part, p.answers, p.findings, p.created_at {_LIVE}
                 where p.id = cast(:p as uuid) and p.user_id = cast(:u as uuid)"""),
        {"p": str(project_id), "u": user_id})).mappings().first()
    if row is None:
        return None
    return {**row, "answers": _json(row["answers"]) or {}, "findings": ProjectFindings.model_validate(_json(row["findings"]) or {})}


async def listing(session: AsyncSession, user_id: str) -> list[dict]:
    rows = (await session.execute(
        text(f"""select p.id, p.roadmap_id, p.kind, p.name, p.repo_url, p.created_at,
                        (select count(*) from project_questions q where q.project_id = p.id) as questions,
                        (select count(*) from project_questions q where q.project_id = p.id and q.my_reason <> '') as reasons,
                        jsonb_array_length(coalesce(p.findings->'findings', '[]'::jsonb)) as findings
                 {_LIVE} where p.user_id = cast(:u as uuid) order by p.created_at desc"""), {"u": user_id})).mappings().all()
    return [dict(r) for r in rows]


async def latest_job(session: AsyncSession, project_id: UUID, roadmap_id: UUID, user_id: str) -> LatestJob | None:
    row = (await session.execute(
        text("""select id, kind, status, stage, null as module_id, null as concept_id, updated_at from jobs
                where roadmap_id = cast(:r as uuid) and user_id = cast(:u as uuid) and kind = 'project_questions' and counts->>'project_id' = :p
                order by created_at desc, id desc limit 1"""),
        {"r": str(roadmap_id), "u": user_id, "p": str(project_id)})).mappings().first()
    return None if row is None else LatestJob(**row)


async def save_findings(session: AsyncSession, project_id: UUID, findings: ProjectFindings, commit_sha: str | None) -> None:
    await session.execute(
        text("update projects set findings = cast(:f as jsonb), commit_sha = :s where id = cast(:p as uuid)"),
        {"f": findings.model_dump_json(), "s": commit_sha, "p": str(project_id)})


async def questions(session: AsyncSession, project_id: UUID) -> list[dict]:
    rows = (await session.execute(
        text("""select id, chain, position, question, answer, checks, mistake, label, links, my_reason
                from project_questions where project_id = cast(:p as uuid) order by chain, position"""),
        {"p": str(project_id)})).mappings().all()
    return [{**r, "links": _json(r["links"]) or []} for r in rows]


async def add_questions(session: AsyncSession, roadmap_id: UUID, project_id: UUID, chain: str, rows: list[dict]) -> None:
    """`rows`: question, answer, checks, mistake, label, links. They go after the chain's last question."""
    start = (await session.execute(
        text("select coalesce(max(position), 0) from project_questions where project_id = cast(:p as uuid) and chain = :c"),
        {"p": str(project_id), "c": chain})).scalar()
    for offset, row in enumerate(rows, start=1):
        await session.execute(
            text("""insert into project_questions (roadmap_id, project_id, chain, position, question, answer, checks, mistake, label, links)
                    values (cast(:r as uuid), cast(:p as uuid), :chain, :position, :question, :answer, :checks, :mistake, :label,
                            cast(:links as jsonb))"""),
            {**row, "links": json.dumps(row["links"]), "r": str(roadmap_id), "p": str(project_id), "chain": chain, "position": int(start) + offset})


async def set_reason(session: AsyncSession, project_id: UUID, question_id: UUID, *, answer: str, my_reason: str) -> None:
    await session.execute(
        text("update project_questions set answer = :a, my_reason = :m where id = cast(:q as uuid) and project_id = cast(:p as uuid)"),
        {"a": answer, "m": my_reason, "q": str(question_id), "p": str(project_id)})
