"""
personal_runner.py - fit one stage of a roadmap to one learner: raise the topics their own words ask for, add the ones that are missing.

Why this file exists:
- A stage (copied from a prepared subject, or planned) is usable without this. The personal part needs one model call, and for a prepared stage
  one more for the notes of added topics (a planned stage writes all its notes when it is first opened).
- Everything is written in one transaction at the end, so there is never half a personal part.
"""
from collections.abc import Awaitable, Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import subjects as agent
from app.algorithms import personal
from app.algorithms.core_match import name_key
from app.algorithms.subjects import Source
from app.db import stages_repo, subjects_repo
from app.ingestion.embedder import Embedder
from app.limits import get_limits
from app.llm.gateway import LLMError

Guard = Callable[[AsyncSession], Awaitable[None]]      # raises when the job was stopped: called inside the writing transaction


async def _not_listed(extras: list[personal.Extra], titles: list[str], embedder: Embedder) -> list[personal.Extra]:
    """Drop added topics that mean the same as a topic the roadmap already has (the free local embedding model; no language model)."""
    if not extras or not titles:
        return extras
    vectors = await embedder.embed([e.title for e in extras] + titles)          # length 1, so the dot product is the cosine
    listed, at = vectors[len(extras):], get_limits().cores.overlap_similarity
    return [e for e, v in zip(extras, vectors) if max(sum(a * b for a, b in zip(v, other)) for other in listed) < at]


async def fit_stage(
    *, factory, roadmap_id: UUID, user_id: str, stage: str, title: str, sources: list[Source], model: agent.Model, embedder: Embedder,
    notes_now: bool, guard: Guard,
) -> dict[str, int]:
    """Ask once, check the answer in code, write it. Returns {raised, added, dropped}. Raises LLMError; then nothing was written."""
    limits = get_limits().subjects
    async with factory() as session:
        topics = await subjects_repo.topics(session, roadmap_id, stage)
        elsewhere = [t["title"] for t in await stages_repo.existing_topics(session, roadmap_id, stage)]
    listed = {t["slug"]: t["title"] for t in topics}
    answer = await agent.personal(model, title, listed, sources)
    checked = personal.check(answer, topics=listed, texts=sources, max_raised=limits.max_raised, max_added=limits.max_added)
    before = len(checked.added)
    checked.added = await _not_listed(checked.added, list(listed.values()) + elsewhere, embedder)

    notes = {}
    if checked.added and notes_now:
        written = await agent.write_notes(model, title, [(e.title, e.why.quote) for e in checked.added])
        by_name = {name_key(n.title): n for n in written.topics}
        notes = {e.title: by_name[name_key(e.title)] for e in checked.added if name_key(e.title) in by_name}
        if any(not notes.get(e.title) or not notes[e.title].description.strip() for e in checked.added):
            raise LLMError("The model did not write notes for every added topic.", kind="bad_output")

    counts = {"raised": 0, "added": 0, "dropped": checked.dropped + before - len(checked.added)}
    async with factory() as session, session.begin():
        await guard(session)
        now = await subjects_repo.load_built(session, roadmap_id, user_id)          # it may have been deleted meanwhile
        row = next((s for s in now["stages"] if s["slug"] == stage), None) if now else None
        if row is None or row["plan"].get("personal", {}).get("state") not in ("pending", "failed"):
            return counts
        raised, added = await subjects_repo.apply_personal(session, roadmap_id, stage, checked, notes)
        await subjects_repo.set_personal(session, roadmap_id, stage, {"state": "done", "raised": raised, "added": added})
        await stages_repo.reorder(session, roadmap_id, [s["slug"] for s in now["stages"]])      # raising moved steps: keep stages together
    return counts | {"raised": raised, "added": added}
