"""
path_runner.py - the background job of kind `build_path`, and the database store it uses.

Why this file exists:
- `POST /roadmaps/{id}/path` must answer at once; the educator call can take a minute on the free tier. This wraps
  `pipeline/path_builder.build_path` the way `resolve_runner.py` wraps the resolver: job row updates per stage, an overall deadline,
  every outcome written to the job row (it never raises), the learner's key used for the educator call only and never stored or logged.
- Building is repeatable: it reads the candidates (never overwritten) and rewrites `chosen_segments`, so re-running after a gap is
  filled or a module is re-resolved gives a fresh, consistent path.
"""
import asyncio
import logging
from uuid import UUID

from app.db import path_repo, repo
from app.ingestion.ledger import BudgetExceeded
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError
from app.pipeline.path_builder import BuildError, PathDeps, build_path
from app.pipeline.resolve_runner import get_embedder
from app.pipeline.runner import SessionFactory, _default_factory, tally

log = logging.getLogger("studygraph.path")

BUILD_DEADLINE_SECONDS = 600


class DbPathStore:
    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory

    async def load_module(self, roadmap_id, user_id, module_id):
        async with self.factory() as session:
            return await path_repo.load_module_input(session, roadmap_id, user_id, module_id)

    async def load_videos(self, youtube_ids):
        async with self.factory() as session:
            return await path_repo.load_videos(session, youtube_ids)

    async def save_steps(self, roadmap_id, steps):
        async with self.factory() as session, session.begin():
            await path_repo.save_steps(session, roadmap_id, steps)


async def run_build_path_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, module_id: UUID, provider: str, api_key: str,
    session_factory: SessionFactory | None = None, deps: PathDeps | None = None, deadline_seconds: float = BUILD_DEADLINE_SECONDS,
) -> None:
    """Run one build_path job. Never raises: every outcome ends in the job row."""
    factory = session_factory or _default_factory()
    records: list[CallRecord] = []
    recorder_token = gateway.call_recorder.set(records)
    label_token = gateway.call_label.set(str(job_id)[:8])

    async def write(fn, *args, **kwargs) -> None:
        async with factory() as session, session.begin():
            await fn(session, *args, **kwargs)

    async def on_stage(name: str) -> None:
        log.info("build_path job %s stage: %s", job_id, name)
        await write(repo.update_job, job_id, stage=name)

    async def fail(kind: str, message: str, counts: dict[str, int]) -> None:
        log.warning("build_path job %s failed (%s): %s", job_id, kind, message)
        try:
            await write(repo.update_job, job_id, status="needs_key" if kind == "auth" else "failed",
                        error=repo.format_error(kind, message), counts=counts | tally(records, provider))
        except Exception:
            log.exception("build_path job %s: could not record the failure", job_id)

    counts: dict[str, int] = {}
    try:
        await write(repo.update_job, job_id, status="running", stage="starting")
        deps = deps or PathDeps(store=DbPathStore(factory), provider=provider, api_key=api_key, embedder=get_embedder())
        try:
            async with asyncio.timeout(deadline_seconds):
                counts = await build_path(deps, roadmap_id=str(roadmap_id), user_id=user_id, module_id=str(module_id), on_stage=on_stage)
            await write(repo.update_job, job_id, status="done", stage="done", counts=counts | tally(records, provider), error=None)
        except BuildError as err:
            await fail(err.kind, str(err), counts)
        except BudgetExceeded as err:
            await fail("budget", f"{err} Nothing was saved.", counts)
        except LLMError as err:
            await fail(err.kind, f"{err} Nothing was saved; run it again.", counts)
        except TimeoutError:
            await fail("deadline", "The job took longer than 10 minutes. Nothing was saved; run it again.", counts)
        except Exception:
            log.exception("build_path job %s: unexpected error", job_id)
            await fail("internal", "An unexpected error stopped the job. Nothing was saved.", counts)
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
