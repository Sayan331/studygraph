"""
fill_runner.py - the background job of kind `fill_gaps` (and `regenerate_node`, which is the same job for one concept).

Why this file exists: `fill_gaps` can take minutes (searches, a transcript, several LLM calls), so like resolve and build_path it runs
as a job: stage updates on the job row, an overall deadline, every outcome written to the job row, and it never raises.
- Web search is optional: with no key in backend/.env the article stage is skipped (and counted), the rest still runs.
- The learner's LLM key is a plain argument, never stored or logged.
- When it stops, finished or not, what it found is copied into what the screens show (`path_repo.show_found`), before the job says "done".
"""
import asyncio
import logging
from uuid import UUID

from app.db import path_repo, repo
from app.ingestion.ledger import BudgetExceeded, DbLedger
from app.ingestion.websearch import LimitedSearch, SearchNotConfigured, make_web_search
from app.limits import get_limits
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError
from app.pipeline.gap_filler import GapDeps, fill_gaps
from app.pipeline.resolve_runner import build_deps
from app.pipeline.resolver import ResolveError
from app.pipeline.runner import SessionFactory, _default_factory, tally
from app.settings import get_settings

log = logging.getLogger("studygraph.gaps")

FILL_DEADLINE_SECONDS = 900


def build_gap_deps(factory: SessionFactory, provider: str, api_key: str, roadmap_id: str | None = None, job_id: UUID | None = None,
                   user_id: str | None = None) -> GapDeps:
    settings = get_settings()
    base = build_deps(factory, provider, api_key, roadmap_id, job_id, user_id)
    try:
        search = LimitedSearch(make_web_search(DbLedger(factory), settings.tavily_api_key, settings.serper_api_key),
                               get_limits().web_search.per_roadmap)
    except SearchNotConfigured:
        search = None
    return GapDeps(base, search=search)


async def run_fill_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, module_id: UUID, provider: str, api_key: str, refill: bool = False,
    only_concept_ids: set[str] | None = None, video_only: bool = False, session_factory: SessionFactory | None = None, deps: GapDeps | None = None,
    deadline_seconds: float = FILL_DEADLINE_SECONDS,
) -> None:
    factory = session_factory or _default_factory()
    records: list[CallRecord] = []
    recorder_token = gateway.call_recorder.set(records)
    label_token = gateway.call_label.set(str(job_id)[:8])

    async def write(fn, *args, **kwargs) -> None:
        async with factory() as session, session.begin():
            await fn(session, *args, **kwargs)

    async def on_stage(name: str) -> None:
        log.info("fill_gaps job %s stage: %s", job_id, name)
        await write(repo.update_job, job_id, stage=name)

    async def fail(kind: str, message: str, counts: dict) -> None:
        log.warning("fill_gaps job %s failed (%s): %s", job_id, kind, message)
        try:
            await write(repo.update_job, job_id, status="needs_key" if kind == "auth" else "failed",
                        error=repo.format_error(kind, message), counts=counts | tally(records, provider))
        except Exception:
            log.exception("fill_gaps job %s: could not record the failure", job_id)

    counts: dict = {}
    try:
        settings = get_settings()
        if deps is None and not (settings.youtube_api_key and settings.supadata_api_key):
            await fail("not_configured", "The server has no YouTube or Supadata key configured.", counts)
            return
        await write(repo.update_job, job_id, status="running", stage="starting", counts={"credits_used": 0})
        try:
            deps = deps or build_gap_deps(factory, provider, api_key, str(roadmap_id), job_id, user_id)
            searched = only_concept_ids                  # the concepts whose screens may change: the same ones fill_gaps will pick
            if searched is None:
                async with factory() as session:
                    searched = await repo.gap_concept_ids(session, str(roadmap_id), str(module_id), refill or video_only)
            try:
                async with asyncio.timeout(deadline_seconds):
                    counts = await fill_gaps(deps, roadmap_id=str(roadmap_id), user_id=user_id, module_id=str(module_id), refill=refill,
                                             only_concept_ids=only_concept_ids, video_only=video_only, on_stage=on_stage)
            finally:                                     # also when it stopped half way: what was found is saved, so it is shown
                await write(path_repo.show_found, str(roadmap_id), searched)
            await write(repo.update_job, job_id, status="done", stage="done", counts=counts | tally(records, provider), error=None)
        except ResolveError as err:
            await fail(err.kind, str(err), counts)
        except BudgetExceeded as err:
            await fail("budget", f"{err} Finished work is kept; try again after the quota resets.", counts)
        except LLMError as err:
            await fail(err.kind, f"{err} Finished work is kept; the same request continues from there.", counts)
        except TimeoutError:
            await fail("deadline", "The job took longer than 15 minutes. Finished work is kept; run it again to continue.", counts)
        except Exception:
            log.exception("fill_gaps job %s: unexpected error", job_id)
            await fail("internal", "An unexpected error stopped the job. Finished work is kept.", counts)
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
