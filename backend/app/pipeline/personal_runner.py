"""
personal_runner.py - the background job of kind `build_stages`: fit a copied prepared subject to one learner.

Why this file exists:
- The copy itself is instant and is already usable. The personal part needs one model call (and one more for notes, if topics are added), so it
  runs behind the screen. If it fails, the roadmap still works and offers "try again".
- Everything is written in one transaction at the end, so there is never half a personal part.
- Only ids and error kinds are logged: a log must not hold what somebody typed or a job description.
"""
import asyncio
import logging
from uuid import UUID

from app.agents import subjects as agent
from app.algorithms import personal
from app.algorithms.core_match import name_key
from app.algorithms.subjects import Source
from app.db import repo, subjects_repo
from app.ingestion.embedder import Embedder
from app.limits import get_limits
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError
from app.pipeline.resolve_runner import get_embedder
from app.pipeline.runner import SessionFactory, _default_factory, tally

log = logging.getLogger("studygraph.subjects")

DEADLINE_SECONDS = 420


async def _not_listed(extras: list[personal.Extra], titles: list[str], embedder: Embedder) -> list[personal.Extra]:
    """Drop added topics that mean the same as a topic the subject already has (the free local embedding model; no language model)."""
    if not extras or not titles:
        return extras
    vectors = await embedder.embed([e.title for e in extras] + titles)          # length 1, so the dot product is the cosine
    listed, at = vectors[len(extras):], get_limits().cores.overlap_similarity
    return [e for e, v in zip(extras, vectors) if max(sum(a * b for a, b in zip(v, other)) for other in listed) < at]


async def run_personal_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, provider: str, api_key: str, session_factory: SessionFactory | None = None,
    embedder: Embedder | None = None, deadline_seconds: float = DEADLINE_SECONDS,
) -> None:
    """Never raises: every outcome ends in the job row and in the stage's `plan.personal`."""
    factory = session_factory or _default_factory()
    limits = get_limits().subjects
    records: list[CallRecord] = []
    recorder_token = gateway.call_recorder.set(records)
    label_token = gateway.call_label.set(str(job_id)[:8])
    counts: dict[str, int] = {}
    stage: str | None = None

    async def write(fn, *args, **kwargs):
        async with factory() as session, session.begin():
            return await fn(session, *args, **kwargs)

    async def fail(kind: str, message: str) -> None:
        log.warning("personal job %s failed (%s)", job_id, kind)
        try:
            if stage:
                await write(subjects_repo.set_personal, roadmap_id, stage, {"state": "failed"})
            await write(repo.update_job, job_id, status="needs_key" if kind == "auth" else "failed",
                        error=repo.format_error(kind, message.replace(api_key, "[key]")), counts=counts | tally(records, provider))
        except Exception as exc:
            log.error("personal job %s: could not record the failure (%s)", job_id, type(exc).__name__)

    async def work() -> None:
        nonlocal stage
        async with factory() as session:
            built = await subjects_repo.load_built(session, roadmap_id, user_id)
            waiting = [s for s in built["stages"] if s["plan"].get("personal", {}).get("state") in ("pending", "failed")] if built else []
            if not waiting:
                return                                  # deleted, or already done: nothing to ask and nothing to write
            stage, title = waiting[0]["slug"], waiting[0]["title"]
            topics = await subjects_repo.topics(session, roadmap_id, stage)
        texts = [Source(t["reason_from"], t["text"], t.get("project", "")) for t in built["analysis"].get("texts", [])]
        listed = {t["slug"]: t["title"] for t in topics}
        model = agent.Model(provider=provider, api_key=api_key, patience="background")

        await write(repo.update_job, job_id, stage="fitting")
        answer = await agent.personal(model, title, listed, texts)
        checked = personal.check(answer, topics=listed, texts=texts, max_raised=limits.max_raised, max_added=limits.max_added)
        before = len(checked.added)
        checked.added = await _not_listed(checked.added, list(listed.values()), embedder or get_embedder())
        counts.update(raised=len(checked.raised), added=len(checked.added), dropped=checked.dropped + before - len(checked.added))

        notes = {}
        if checked.added:
            await write(repo.update_job, job_id, stage="writing", counts=counts)
            written = await agent.write_notes(model, title, [(e.title, e.why.quote) for e in checked.added])
            by_name = {name_key(n.title): n for n in written.topics}
            notes = {e.title: by_name[name_key(e.title)] for e in checked.added if name_key(e.title) in by_name}
            if any(not notes.get(e.title) or not notes[e.title].description.strip() for e in checked.added):
                raise LLMError("The model did not write notes for every added topic.", kind="bad_output")

        async with factory() as session, session.begin():
            now = await subjects_repo.load_built(session, roadmap_id, user_id)          # it may have been deleted meanwhile
            state = next((s["plan"].get("personal", {}).get("state") for s in now["stages"] if s["slug"] == stage), None) if now else None
            if state not in ("pending", "failed"):
                return
            raised, added = await subjects_repo.apply_personal(session, roadmap_id, stage, checked, notes)
            await subjects_repo.set_personal(session, roadmap_id, stage, {"state": "done", "raised": raised, "added": added})
            # the form's texts were kept only for this job (and a retry): drop them, so only the subjects and their short quotes stay
            await subjects_repo.save_analysis(session, roadmap_id, {k: v for k, v in now["analysis"].items() if k != "texts"})

    try:
        await write(repo.update_job, job_id, status="running", stage="starting")
        try:
            async with asyncio.timeout(deadline_seconds):
                await work()
            await write(repo.update_job, job_id, status="done", stage="done", counts=counts | tally(records, provider), error=None)
        except LLMError as err:
            await fail(err.kind, str(err))
        except TimeoutError:
            await fail("deadline", "This took too long. The roadmap works without it: try again.")
    except Exception as exc:          # only the type: a database error message can hold what the learner typed
        await fail("internal", f"Something went wrong ({type(exc).__name__}). The roadmap works without the personal part.")
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
