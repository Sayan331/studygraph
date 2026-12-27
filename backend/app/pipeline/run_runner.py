"""
run_runner.py - the background job of kind `run_roadmap`: the whole orchestrated run for a planned roadmap.

Why this file exists: it connects the LangGraph orchestrator (pipeline/orchestrator.py) to the real stages and to the job row.
- The stages are the same functions the single jobs use (`resolve_module`, `fill_gaps`, `build_path`, `review_path`), called in-process
  with one set of dependencies, so one job row shows the whole run and LLM calls are tallied once.
- The review loop's fill and rebuild steps call `fill_gaps` and `build_path` for just the modules and concepts the reviewer flagged.
- Resumable: nothing is held in memory that the database does not also know (see the orchestrator). A server restart marks the job
  `needs_key` (`repo.interrupt_unfinished_jobs`); sending the same POST again with the key continues from what is saved.
- The overall deadline is one hour (module 15 minutes x several); the learner's key is a plain argument, never stored.
"""
import asyncio
import logging
from uuid import UUID

from app.agents.reviewer import run_reviewer
from app.db import repo
from app.ingestion.ledger import BudgetExceeded
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError
from app.pipeline import path_runner
from app.pipeline.fill_runner import build_gap_deps
from app.pipeline.gap_filler import fill_gaps
from app.pipeline.orchestrator import ModuleProgress, OrchestratorDeps, run_roadmap
from app.pipeline.path_builder import BuildError, PathDeps, build_path
from app.pipeline.resolve_runner import get_embedder
from app.pipeline.resolver import ResolveError, resolve_module
from app.pipeline.review_loop import ReviewDeps, review_path
from app.pipeline.runner import SessionFactory, _default_factory, tally
from app.schemas.profile import LearnerProfile
from app.schemas.review import ReviewRecord
from app.db import path_repo
from app.settings import get_settings

log = logging.getLogger("studygraph.run")

RUN_DEADLINE_SECONDS = 3600


class DbRunStore:
    def __init__(self, factory: SessionFactory, user_id: str) -> None:
        self.factory, self.user_id = factory, user_id

    async def module_ids(self, roadmap_id, user_id):
        async with self.factory() as session:
            return await repo.module_ids(session, roadmap_id, user_id)

    async def module_progress(self, roadmap_id, module_id):
        async with self.factory() as session:
            return ModuleProgress(*await repo.module_progress(session, roadmap_id, module_id))

    async def is_reviewed(self, roadmap_id):
        async with self.factory() as session:
            return await repo.is_reviewed(session, roadmap_id)


class DbReviewStore:
    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory

    async def load_path(self, roadmap_id, user_id):
        from uuid import UUID as _U
        async with self.factory() as session:
            return await path_repo.load_path(session, _U(roadmap_id), user_id, skip_prepared=True)

    async def load_context(self, roadmap_id, user_id):
        async with self.factory() as session:
            profile, topics = await repo.load_review_context(session, roadmap_id, user_id)
        return (LearnerProfile.model_validate(profile) if profile else None), topics

    async def save_review(self, roadmap_id, record: ReviewRecord):
        async with self.factory() as session, session.begin():
            await repo.save_review(session, roadmap_id, record.model_dump_json())


def build_orchestrator(factory: SessionFactory, *, roadmap_id: str, user_id: str, provider: str, api_key: str,
                       job_id: UUID | None = None) -> OrchestratorDeps:
    gap_deps = build_gap_deps(factory, provider, api_key, roadmap_id, job_id, user_id)
    path_deps = PathDeps(store=path_runner.DbPathStore(factory), provider=provider, api_key=api_key, embedder=get_embedder())
    kw = {"roadmap_id": roadmap_id, "user_id": user_id}

    async def resolve(module_id: str) -> dict:
        return await resolve_module(gap_deps.resolve, module_id=module_id, **kw)

    async def fill(module_id: str) -> dict:
        return await fill_gaps(gap_deps, module_id=module_id, **kw)

    async def build(module_id: str) -> dict:
        return await build_path(path_deps, module_id=module_id, **kw)

    async def review_fill(module_id: str, concept_ids: set[str], video_only: bool = False) -> dict[str, str]:
        return (await fill_gaps(gap_deps, module_id=module_id, only_concept_ids=concept_ids, video_only=video_only, **kw))["outcomes"]

    async def rebuild(module_id: str) -> None:
        await build_path(path_deps, module_id=module_id, **kw)

    async def reviewer(profile, topics, path):                    # a reviewer from another provider would be built here instead
        return await run_reviewer(profile, topics, path, provider=provider, api_key=api_key)

    async def review() -> ReviewRecord:
        return await review_path(ReviewDeps(store=DbReviewStore(factory), review=reviewer, fill=review_fill, rebuild=rebuild), **kw)

    return OrchestratorDeps(store=DbRunStore(factory, user_id), resolve=resolve, fill=fill, build=build, review=review)


async def run_roadmap_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, provider: str, api_key: str, session_factory: SessionFactory | None = None,
    deps: OrchestratorDeps | None = None, deadline_seconds: float = RUN_DEADLINE_SECONDS, module_id: UUID | None = None,
) -> None:
    """Run one whole-roadmap job (or, with `module_id`, prepare just that module on demand). Never raises: every outcome ends in the job row."""
    factory = session_factory or _default_factory()
    records: list[CallRecord] = []
    recorder_token = gateway.call_recorder.set(records)
    label_token = gateway.call_label.set(str(job_id)[:8])

    async def write(fn, *args, **kwargs) -> None:
        async with factory() as session, session.begin():
            await fn(session, *args, **kwargs)

    async def on_stage(name: str) -> None:
        log.info("run job %s stage: %s", job_id, name)
        await write(repo.update_job, job_id, stage=name)

    async def fail(kind: str, message: str, counts: dict) -> None:
        log.warning("run job %s failed (%s): %s", job_id, kind, message)
        try:
            await write(repo.update_job, job_id, status="needs_key" if kind == "auth" else "failed",
                        error=repo.format_error(kind, message), counts=counts | tally(records, provider))
        except Exception:
            log.exception("run job %s: could not record the failure", job_id)

    counts: dict = {}
    try:
        settings = get_settings()
        if deps is None and not (settings.youtube_api_key and settings.supadata_api_key):
            await fail("not_configured", "The server has no YouTube or Supadata key configured.", counts)
            return
        await write(repo.update_job, job_id, status="running", stage="starting", counts={"credits_used": 0})
        await write(repo.set_roadmap_status, roadmap_id, "resolving")
        try:
            deps = deps or build_orchestrator(factory, roadmap_id=str(roadmap_id), user_id=user_id, provider=provider, api_key=api_key, job_id=job_id)
            async with asyncio.timeout(deadline_seconds):
                counts = await run_roadmap(deps, roadmap_id=str(roadmap_id), user_id=user_id, only_module=str(module_id) if module_id else None, on_stage=on_stage)
            await write(repo.update_job, job_id, status="done", stage="done", counts=counts | tally(records, provider), error=None)
        except (ResolveError, BuildError) as err:
            await fail(err.kind, str(err), counts)
        except LookupError as err:
            await fail("not_planned", str(err), counts)
        except BudgetExceeded as err:
            await fail("budget", f"{err} Finished work is kept; send the same request again after the quota resets.", counts)
        except LLMError as err:
            await fail(err.kind, f"{err} Finished work is kept; send the same request again to continue.", counts)
        except TimeoutError:
            await fail("deadline", "The run took longer than one hour. Finished work is kept; send the same request again to continue.", counts)
        except Exception:
            log.exception("run job %s: unexpected error", job_id)
            await fail("internal", "An unexpected error stopped the run. Finished work is kept.", counts)
        finally:
            try:
                await write(repo.set_roadmap_status, roadmap_id, "ready")
            except Exception:
                log.exception("run job %s: could not restore the roadmap status", job_id)
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
