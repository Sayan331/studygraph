"""Run roadmap generation jobs."""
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
    """Return a market search function when a key is configured."""
    from app.ingestion.ledger import DbLedger
    from app.ingestion.websearch import LimitedSearch, SearchNotConfigured, make_web_search
    settings = get_settings()
    try:
        return LimitedSearch(make_web_search(ledger or DbLedger(factory), settings.tavily_api_key, settings.serper_api_key), market_analyst.QUERIES)
    except SearchNotConfigured:
        return None


def get_embedder():
    from app.pipeline.resolve_runner import get_embedder as shared
    return shared()


log = logging.getLogger("studygraph.runner")

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass
class _JobState:
    """State retained if the deadline handler cancels the work."""

    progress: ArchitectProgress | None = None
    outline_saved: bool = False
    counts: dict[str, int] = field(default_factory=dict)
    web: CountingLedger | None = None
    order: list[str] | None = None
    priorities: dict[str, tuple[str, int]] = field(default_factory=dict)

    def web_credits(self) -> dict[str, int]:
        return {"web_credits_used": self.web.net("web_searches") if self.web else 0}


async def _web_credits_left(factory, user_id: str) -> int:
    async with factory() as session:
        used = await quota_repo.web_credits_today(session, user_id)
    return max(0, get_limits().per_user.web_searches_per_day - used)


def tally(records: list[CallRecord], provider: str) -> dict[str, Any]:
    """Summarize every provider request, including failures and retries."""
    strong_models = set() if gateway.same_model(provider) else {resolve_model(provider, "strong")}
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
    from app.db.session import SessionLocal   # Import late because this module needs DATABASE_URL.
    return SessionLocal


async def run_generate_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, intake=None, provider: str, api_key: str,
    resume: bool = False, session_factory: SessionFactory | None = None,
    deadline_seconds: float | None = None,
) -> None:
    factory = session_factory or _default_factory()
    settings = get_settings()
    state = _JobState()
    records: list[CallRecord] = []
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
        async with factory() as session, session.begin():
            await fn(session, *args, **kwargs)

    async def stage(name: str, counts: dict[str, int] | None = None) -> None:
        log.info("job %s stage: %s", job_id, name)
        fields = {"stage": name} | ({"counts": counts} if counts is not None else {})
        await write(repo.update_job, job_id, **fields)

    async def checkpoint(progress: ArchitectProgress) -> None:
        state.progress = progress
        if not state.outline_saved:       # Keep the slow outline step after a later failure.
            await write(repo.save_outline, roadmap_id, progress.outline)
            state.outline_saved = True
        if new_planner and progress.details:   # Save finished modules as they arrive so retries can resume.
            await write(repo.save_details, roadmap_id, progress.details)
        state.counts = {
            "concepts": len(progress.outline.concepts), "modules": len(progress.outline.modules),
            "modules_done": _modules_done(progress),
        }
        await write(repo.update_job, job_id, counts=state.counts)

    async def save_step(patch: dict[str, Any], numbers: dict[str, int]) -> None:
        """Save a planner step and update job progress."""
        await write(repo.merge_plan, roadmap_id, patch)
        state.counts = numbers
        await write(repo.update_job, job_id, counts=numbers)

    async def planned(progress: ArchitectProgress, order: list[str], priorities: dict[str, tuple[str, int]]) -> None:
        state.progress, state.order, state.priorities = progress, order, priorities

    async def fail(kind: str, message: str) -> None:
        log.warning("job %s failed (%s): %s", job_id, kind, message)
        try:
            status = "needs_key" if kind == "auth" else "failed"
            await write(repo.update_job, job_id, status=status, error=repo.format_error(kind, message),
                        counts=state.counts | tally(records, provider) | state.web_credits())
            await write(repo.set_roadmap_status, roadmap_id, "failed")
        except Exception:
            log.exception("job %s: could not record the failure", job_id)

    async def keep_finished_work(_reason: str) -> str:
        """Save the outline and completed modules after a failure."""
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
        if use_areas:
            log.info("job %s planner step %s: answered by %s", job_id, what, result.calls[-1].model)

    started = asyncio.get_running_loop().time()
    await write(repo.update_job, job_id, status="running", stage="profiler")
    saved = None
    use_areas = new_planner and not resume
    if use_areas:                       # Save the planner choice before work so retries use it again.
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
                # Background requests can wait through provider overloads.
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
                # Use a saved snapshot or model knowledge when the daily search limit is reached.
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
                state.web = CountingLedger(DbLedger(factory), caps={"web_searches": web_left})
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
                async with factory() as session, session.begin():    # Keep partial plans from appearing complete.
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
        state.progress = err.progress
        await fail(err.kind, f"{err}{await keep_finished_work(err.kind)}")
        return
    except LLMError as err:
        await fail(err.kind, f"{err}{await keep_finished_work(err.kind)}")
        return
    except TimeoutError:
        if not limit.expired():
            log.exception("job %s: unexpected TimeoutError", job_id)
            await fail("internal", "Unexpected error (TimeoutError).")
            return
        kept = await keep_finished_work("deadline")
        if use_areas and not kept:
            kept = " Finished steps are saved, and Retry continues from there."
        await fail("deadline", f"The job took longer than {deadline_seconds / 60:.0f} minutes and was stopped.{kept}")
        return
    except Exception as err:
        # Expose only the error type; messages may contain request details.
        log.exception("job %s: unexpected error", job_id)
        await fail("internal", f"Unexpected error ({type(err).__name__}).")
        return

    counts = tally(records, provider) | state.web_credits() | {
        "concepts": len(finished.concepts), "modules": len(finished.modules),
        "modules_done": len(finished.modules), "seconds": round(asyncio.get_running_loop().time() - started),
    }
    await write(repo.update_job, job_id, status="done", stage="done", counts=counts, error=None)
