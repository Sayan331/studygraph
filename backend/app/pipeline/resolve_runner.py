"""
resolve_runner.py - the background job of kind `resolve_module`.

Why this file exists:
- `POST /roadmaps/{id}/resolve` must answer at once; finding videos, fetching transcripts and judging chunks take
  minutes. This wraps `pipeline/resolver.resolve_module` the way `runner.py` wraps the planning pipeline: job row
  updates per stage, an overall deadline, and every outcome written to the job row (it never raises).
- Finished work is kept on any failure: transcripts, chunks, judgements and segments are saved as they are produced,
  and a retry (the same POST again) finds them in the cache, so it only pays for what is missing.
- The learner's LLM key is a plain argument: used for the judge calls, never stored or logged.
"""
import asyncio
import logging
from functools import lru_cache
from uuid import UUID

from app.db import repo
from app.ingestion.ledger import BudgetExceeded, DbLedger
from app.ingestion.embedder import FastEmbedder
from app.ingestion.transcripts import SupadataProvider
from app.ingestion.youtube import YouTubeClient
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError
from app.pipeline.credit_guard import make_credits_left
from app.pipeline.resolve_store import DbResolveStore
from app.pipeline.resolver import Deps, ResolveError, resolve_module
from app.pipeline.runner import SessionFactory, _default_factory, tally
from app.settings import get_settings

log = logging.getLogger("studygraph.resolve")

RESOLVE_DEADLINE_SECONDS = 900      # same 15 minutes as the planning job


@lru_cache
def get_embedder() -> FastEmbedder:
    """One embedder per process: the model loads once (it takes ~200 MB, see the memory gate report)."""
    return FastEmbedder()


def build_deps(factory: SessionFactory, provider: str, api_key: str, roadmap_id: str | None = None) -> Deps:
    settings = get_settings()
    ledger = DbLedger(factory)

    async def earlier() -> int:
        async with factory() as session:
            return await repo.roadmap_credits_used(session, roadmap_id)
    return Deps(store=DbResolveStore(factory), youtube=YouTubeClient(settings.youtube_api_key, ledger),
                transcripts=SupadataProvider(settings.supadata_api_key, ledger), embedder=get_embedder(), ledger=ledger,
                provider=provider, api_key=api_key, credits_left=make_credits_left(earlier, ledger) if roadmap_id else None)


async def run_resolve_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, module_id: UUID, provider: str, api_key: str,
    session_factory: SessionFactory | None = None, deps: Deps | None = None, deadline_seconds: float = RESOLVE_DEADLINE_SECONDS,
) -> None:
    """Run one resolve job. Never raises: every outcome ends in the job row."""
    factory = session_factory or _default_factory()
    records: list[CallRecord] = []
    recorder_token = gateway.call_recorder.set(records)
    label_token = gateway.call_label.set(str(job_id)[:8])

    async def write(fn, *args, **kwargs) -> None:
        async with factory() as session, session.begin():
            await fn(session, *args, **kwargs)

    async def on_stage(name: str) -> None:
        log.info("resolve job %s stage: %s", job_id, name)
        await write(repo.update_job, job_id, stage=name)

    async def fail(kind: str, message: str, counts: dict[str, int]) -> None:
        log.warning("resolve job %s failed (%s): %s", job_id, kind, message)
        try:
            await write(repo.update_job, job_id, status="needs_key" if kind == "auth" else "failed",
                        error=repo.format_error(kind, message), counts=counts | tally(records, provider))
        except Exception:
            log.exception("resolve job %s: could not record the failure", job_id)

    counts: dict[str, int] = {}
    try:
        settings = get_settings()
        if deps is None and not (settings.youtube_api_key and settings.supadata_api_key):
            await fail("not_configured", "The server has no YouTube or Supadata key configured.", counts)
            return
        await write(repo.update_job, job_id, status="running", stage="starting")
        await write(repo.set_roadmap_status, roadmap_id, "resolving")
        deps = deps or build_deps(factory, provider, api_key, str(roadmap_id))
        try:
            async with asyncio.timeout(deadline_seconds):
                counts = await resolve_module(deps, roadmap_id=str(roadmap_id), user_id=user_id, module_id=str(module_id), on_stage=on_stage)
            await write(repo.update_job, job_id, status="done", stage="done", counts=counts | tally(records, provider), error=None)
        except ResolveError as err:
            await fail(err.kind, str(err), counts)
        except BudgetExceeded as err:
            await fail("budget", f"{err} Finished work is kept; try again after the quota resets.", counts)
        except LLMError as err:
            await fail(err.kind, f"{err} Finished work is kept; the same request resumes from the cache.", counts)
        except TimeoutError:
            await fail("deadline", "The job took longer than 15 minutes. Finished work is kept; run it again to continue.", counts)
        except Exception:
            log.exception("resolve job %s: unexpected error", job_id)
            await fail("internal", "An unexpected error stopped the job. Finished work is kept.", counts)
        finally:
            try:
                await write(repo.set_roadmap_status, roadmap_id, "ready")
            except Exception:
                log.exception("resolve job %s: could not restore the roadmap status", job_id)
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
