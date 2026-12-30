"""
runner.py - the background job that turns an intake into a saved roadmap (planning pipeline).

Why this file exists:
- POST /roadmaps must answer at once, but the agents take minutes (strong models on the free tier
  can take 1-2 minutes per call). FastAPI runs `run_generate_job` after the response.
- Steps: profiler -> market analyst -> architect (outline, details) -> study order (toposort) -> save.
  After each step the job row says which stage it is in, so the progress screen can poll it.
- An overall deadline stops a job that would otherwise keep retrying for many minutes. What was
  finished is kept: the outline and the modules whose details exist are saved, and the roadmap is
  marked 'failed' with a clear reason.

Things a beginner may find surprising:
- A background job must open its OWN database sessions. The request's session is closed once the
  response has been sent.
- The learner's key is a plain function argument: it is never written to the database or the logs.
- A retry (`resume=True`) reads the saved intake, profile, market snapshot and architect progress back
  from the database and only does what is missing; the learner passes just their key again.
- With NEW_PLANNER on, a new job plans area by area (agents/area_planner.py) instead of asking the architect for
  everything at once. A retry uses whichever planner STARTED the roadmap, whatever the switch says now.
- Every database write here is its own short transaction, so a job's status is visible to pollers
  immediately and a crash cannot leave a half-saved roadmap.
"""
import asyncio
import logging
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import architect, area_planner, market_analyst, profiler
from app.agents.architect import ArchitectProgress, PartialGraphError
from app.db import quota_repo, repo
from app.ingestion.ledger import CountingLedger, DbLedger
from app.limits import get_limits
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError, resolve_model
from app.settings import NEW_PLANNER_DEADLINE_SECONDS, Settings, get_settings

def market_search(factory, ledger=None):
    """Web search for the market analyst, or None when no key is configured: then the snapshot stays model-knowledge only.
    Capped at two searches per roadmap and counted in the shared ledger (`web_searches`). `ledger` lets the job pass a CountingLedger
    around the shared one, so it can save its own spend in the job's counts."""
    from app.ingestion.ledger import DbLedger
    from app.ingestion.websearch import LimitedSearch, SearchNotConfigured, make_web_search
    settings = get_settings()
    try:
        return LimitedSearch(make_web_search(ledger or DbLedger(factory), settings.tavily_api_key, settings.serper_api_key), market_analyst.QUERIES)
    except SearchNotConfigured:
        return None


def get_embedder():
    """The process's one embedder (the area planner compares topics with it). Imported late: that module imports this one."""
    from app.pipeline.resolve_runner import get_embedder as shared
    return shared()


log = logging.getLogger("studygraph.runner")

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass
class _JobState:
    """What the job knows so far; the deadline handler reads it after cancelling the work."""

    progress: ArchitectProgress | None = None
    outline_saved: bool = False                       # roadmaps.outline already holds step 1's result
    counts: dict[str, int] = field(default_factory=dict)   # last progress numbers, kept for failure reports
    web: CountingLedger | None = None                 # this job's own web-search credits (market analyst), saved as `web_credits_used`
    order: list[str] | None = None                    # area planner only: its study order and priorities, for a partial save
    priorities: dict[str, tuple[str, int]] = field(default_factory=dict)

    def web_credits(self) -> dict[str, int]:
        return {"web_credits_used": self.web.net("web_searches") if self.web else 0}


async def _web_credits_left(factory, user_id: str) -> int:
    """What is left of this learner's daily web searches (credits), counted from their own job rows (creation included)."""
    async with factory() as session:
        used = await quota_repo.web_credits_today(session, user_id)
    return max(0, get_limits().per_user.web_searches_per_day - used)


def tally(records: list[CallRecord], provider: str) -> dict[str, Any]:
    """Numbers computed in code from every request made (failed ones and retries included). If any failed, `failed_by_reason` counts them
    by error kind and HTTP status, e.g. {"unavailable:503": 4, "timeout": 1}, so the reasons outlive the server's logs."""
    strong_models = {resolve_model(provider, "strong")}
    if strong_models == {gateway.GEMINI_HELIUM}:
        strong_models.add(gateway.GEMINI_HELIUM_BACKUP)
    strong = sum(1 for c in records if c.model in strong_models)
    reasons = Counter(f"{c.error_kind}:{c.status}" if c.status else str(c.error_kind) for c in records if not c.ok)
    return ({"failed_by_reason": dict(reasons)} if reasons else {}) | {
        "llm_calls": len(records), "failed_calls": sum(1 for c in records if not c.ok),
        "strong_calls": strong, "cheap_calls": len(records) - strong,
        "fallback_calls": sum(1 for c in records if c.fallback),
        "cut_off_calls": sum(1 for c in records if c.finish_reason == "length"),
        "tokens_out": sum(c.tokens_out for c in records), "thinking_tokens": sum(c.reasoning_tokens for c in records),
    }


def _modules_done(progress: ArchitectProgress) -> int:
    outline = progress.outline
    return sum(
        1 for m in outline.modules
        if all(c.slug in progress.details for c in outline.concepts if c.module == m.slug)
    )


def _default_factory() -> SessionFactory:
    from app.db.session import SessionLocal   # imported late: it needs DATABASE_URL at import time
    return SessionLocal


async def run_generate_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, intake=None, provider: str, api_key: str,
    resume: bool = False, session_factory: SessionFactory | None = None,
    deadline_seconds: float | None = None,
) -> None:
    """Run the whole pipeline. Never raises: every outcome ends in the job row (done or failed).

    resume=True: take the intake and everything already saved from the database (`intake` is ignored)
    and build only what is missing.
    """
    factory = session_factory or _default_factory()
    settings = get_settings()
    state = _JobState()
    records: list[CallRecord] = []     # the gateway appends one per provider request, win or lose
    recorder_token = gateway.call_recorder.set(records)
    label_token = gateway.call_label.set(str(job_id)[:8])
    try:
        await _run(job_id, roadmap_id, user_id, intake, provider, api_key, resume, factory, deadline_seconds, state, records, settings)
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)


async def _run(job_id, roadmap_id, user_id, intake, provider, api_key, resume, factory, deadline_seconds, state, records,
               settings: Settings) -> None:
    new_planner = settings.new_planner

    async def write(fn, *args, **kwargs) -> None:
        """One short transaction per write."""
        async with factory() as session, session.begin():
            await fn(session, *args, **kwargs)

    async def stage(name: str, counts: dict[str, int] | None = None) -> None:
        log.info("job %s stage: %s", job_id, name)
        fields = {"stage": name} | ({"counts": counts} if counts is not None else {})
        await write(repo.update_job, job_id, **fields)

    async def checkpoint(progress: ArchitectProgress) -> None:
        state.progress = progress
        if not state.outline_saved:       # step 1 is the slow, strong-tier part: never lose it
            await write(repo.save_outline, roadmap_id, progress.outline)
            state.outline_saved = True
        if new_planner and progress.details:   # saved as they arrive, so a restart does not lose finished modules
            await write(repo.save_details, roadmap_id, progress.details)
        state.counts = {
            "concepts": len(progress.outline.concepts), "modules": len(progress.outline.modules),
            "modules_done": _modules_done(progress),
        }
        await write(repo.update_job, job_id, counts=state.counts)

    async def save_step(patch: dict[str, Any], numbers: dict[str, int]) -> None:
        """Area planner: keep a finished step, then show how far the job is (which also shows it is alive)."""
        await write(repo.merge_plan, roadmap_id, patch)
        state.counts = numbers
        await write(repo.update_job, job_id, counts=numbers)

    async def planned(progress: ArchitectProgress, order: list[str], priorities: dict[str, tuple[str, int]]) -> None:
        """Area planner: what a failure or the deadline would save, once the list of concepts is fixed."""
        state.progress, state.order, state.priorities = progress, order, priorities

    async def fail(kind: str, message: str) -> None:
        log.warning("job %s failed (%s): %s", job_id, kind, message)
        try:
            status = "needs_key" if kind == "auth" else "failed"
            await write(repo.update_job, job_id, status=status, error=repo.format_error(kind, message),
                        counts=state.counts | tally(records, provider) | state.web_credits())
            await write(repo.set_roadmap_status, roadmap_id, "failed")
        except Exception:   # the database itself is the problem: nothing more we can do
            log.exception("job %s: could not record the failure", job_id)

    async def keep_finished_work(_reason: str) -> str:
        """Save what exists (outline + finished modules). Returns text to append to the message."""
        if state.progress is None:
            return ""
        try:
            if state.order is None:
                await write(repo.save_partial, roadmap_id, state.progress)
            else:
                async with factory() as session, session.begin():
                    await repo.save_partial(session, roadmap_id, state.progress, order=state.order)
                    await repo.set_concept_priority(session, roadmap_id, state.priorities)
        except Exception:
            log.exception("job %s: could not save partial work", job_id)
            return ""
        done, total = len(state.progress.details), len(state.progress.outline.concepts)
        return f" Finished work was kept: {done} of {total} concepts have details."

    def said_by(what: str, result) -> None:
        if use_areas:                  # the area planner logs which model answered every step, these two included
            log.info("job %s planner step %s: answered by %s", job_id, what, result.calls[-1].model)

    started = asyncio.get_running_loop().time()
    await write(repo.update_job, job_id, status="running", stage="profiler")
    saved = None
    use_areas = new_planner and not resume
    if use_areas:                       # written first, so that even a job that fails at once is retried with the same planner
        await write(repo.merge_plan, roadmap_id, {"planner": area_planner.NAME})
    if resume:
        async with factory() as session:
            saved = await repo.load_resume_state(session, roadmap_id, user_id)
        if saved is None or saved.intake is None:
            await fail("not_resumable", "This roadmap has no saved intake, so it cannot be retried. Start a new one.")
            return
        intake = saved.intake
        state.progress = saved.progress
        state.outline_saved = saved.progress is not None
        use_areas = saved.plan.get("planner") == area_planner.NAME
    deadline_seconds = deadline_seconds or (NEW_PLANNER_DEADLINE_SECONDS if use_areas else settings.planning_deadline_seconds)
    # The area planner names the step in a failure and asks again after a wrong or cut-off answer. The other planner is called as before.
    named = area_planner.step if use_areas else lambda _label: nullcontext()
    again = {"attempts": get_limits().planner.step_attempts} if use_areas else {}
    of_profile = {"planner": True} | again if use_areas else {}
    try:
        async with asyncio.timeout(deadline_seconds) as limit:
            if saved and saved.profile:
                profile_value = saved.profile
                log.info("job %s resume: reusing the saved learner profile", job_id)
            else:
                answers = {a.question: a.answer for a in intake.answers if a.answer.strip()}
                # Nobody is waiting on this request, so both cheap steps ride out an overload as the later ones do.
                with named("your learner profile"):
                    profile = await profiler.build_profile(intake, answers, provider=provider, api_key=api_key, patience="background",
                                                           **of_profile)
                profile_value = profile.value
                said_by("learner profile", profile)
                await write(repo.save_learner_profile, roadmap_id, user_id, profile_value)

            await stage("market_analyst")
            domain = ", ".join(intake.topics)
            market_value = None
            if resume:
                async with factory() as session:
                    market_value = await repo.load_latest_market_snapshot(session, domain)
            if market_value is not None:
                log.info("job %s resume: reusing the saved market snapshot", job_id)
            elif (web_left := await _web_credits_left(factory, user_id)) <= 0:
                # The learner has used today's web searches: take a saved snapshot if there is one (free), else the model's own knowledge (search=None). Spend 0.
                async with factory() as session:
                    market_value = await repo.load_latest_market_snapshot(session, domain)
                if market_value is None:
                    log.info("job %s: web-search allowance used up, market analysis from model knowledge only", job_id)
                    with named("what interviewers ask"):
                        market = await market_analyst.analyse(domain, intake.target_role, provider=provider, api_key=api_key, search=None,
                                                              patience="background", **again)
                    market_value = market.value
                    said_by("interview topics", market)
                    await write(repo.save_market_snapshot, market_value)
                else:
                    log.info("job %s: web-search allowance used up, reusing the saved market snapshot", job_id)
            else:
                state.web = CountingLedger(DbLedger(factory), caps={"web_searches": web_left})      # can never spend more than the learner has left today
                with named("what interviewers ask"):
                    market = await market_analyst.analyse(domain, intake.target_role, provider=provider, api_key=api_key,
                                                          search=market_search(factory, state.web), patience="background", **again)
                market_value = market.value
                said_by("interview topics", market)
                await write(repo.save_market_snapshot, market_value)

            await stage("architect")
            if use_areas:
                plan = await area_planner.build_plan(
                    intake, profile_value, market_value, provider=provider, api_key=api_key, saved=saved.plan if saved else {},
                    save=save_step, embedder=get_embedder(), checkpoint=planned)
                await stage("saving")
                async with factory() as session, session.begin():    # all of it or none: a half-written plan must never look finished
                    await repo.save_graph(session, roadmap_id, plan.graph, plan.order)
                    await repo.set_concept_priority(session, roadmap_id, plan.priorities)
                    await repo.merge_plan(session, roadmap_id, {"result": plan.record})
                    await repo.set_roadmap_status(session, roadmap_id, "ready")
                finished = plan.graph
            else:
                graph = await architect.build_graph(
                    intake, profile_value, market_value, provider=provider, api_key=api_key,
                    on_progress=lambda message: log.info("job %s architect: %s", job_id, message),
                    checkpoint=checkpoint, resume=saved.progress if saved else None, free_slot_while_waiting=new_planner,
                )

                await stage("saving")
                order = architect.study_order(graph.value)
                await write(repo.save_graph, roadmap_id, graph.value, order)
                await write(repo.set_roadmap_status, roadmap_id, "ready")
                finished = graph.value
    except repo.RoadmapHasWork as err:
        await fail("has_work", f"{err} Nothing was deleted.")
        return
    except PartialGraphError as err:
        state.progress = err.progress          # the architect's own, final view of what is finished
        await fail(err.kind, f"{err}{await keep_finished_work(err.kind)}")
        return
    except LLMError as err:
        await fail(err.kind, f"{err}{await keep_finished_work(err.kind)}")
        return
    except TimeoutError:
        if not limit.expired():      # a timeout from somewhere else is a bug, not our deadline
            log.exception("job %s: unexpected TimeoutError", job_id)
            await fail("internal", "Unexpected error (TimeoutError).")
            return
        kept = await keep_finished_work("deadline")
        if use_areas and not kept:
            kept = " Finished steps are saved, and Retry continues from there."
        await fail("deadline", f"The job took longer than {deadline_seconds / 60:.0f} minutes and was stopped.{kept}")
        return
    except Exception as err:
        # Only the type name: the message could contain request details.
        log.exception("job %s: unexpected error", job_id)
        await fail("internal", f"Unexpected error ({type(err).__name__}).")
        return

    counts = tally(records, provider) | state.web_credits() | {
        "concepts": len(finished.concepts), "modules": len(finished.modules),
        "modules_done": len(finished.modules), "seconds": round(asyncio.get_running_loop().time() - started),
    }
    await write(repo.update_job, job_id, status="done", stage="done", counts=counts, error=None)
