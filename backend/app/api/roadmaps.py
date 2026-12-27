"""
roadmaps.py - start a roadmap and read it back.

Why this file exists:
- POST /roadmaps takes the learner's intake plus their own LLM key (headers X-LLM-Key and
  X-LLM-Provider, bring-your-own-key), creates the roadmap and a job, starts the pipeline in the
  background and answers at once with the ids. The key is handed to the background task in memory only:
  it is not stored, not logged and not part of any response.
- POST /roadmaps/{id}/path starts the `build_path` job for one resolved module (choose segments, educator); GET /roadmaps/{id}/path
  returns the ordered path with timestamped segments and gap slots (never transcript text).
- GET /roadmaps lists the learner's roadmaps ("My roadmaps"); PUT /roadmaps/{id}/progress/{concept_id} ticks or unticks one concept for them.
- GET /roadmaps/{id}/stages and .../stages/{stage_id} serve a curated (imported) roadmap: its stages and modules, then one stage at a time.
- GET /roadmaps/{id} returns the whole graph and the study order once the job has finished (or what
  was kept, with status 'failed', if it stopped early).
"""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import require_writable
from app.api.deps import current_user_id, invited_user_id, optional_user_id
from app.db import curated_view_repo, path_repo, progress_repo, repo, stage_view_repo
from app.db.session import get_session
from app.agents import profiler
from app.llm.gateway import LLMError, load_models
from app.limits import get_limits
from app.settings import get_settings
from app.pipeline.fill_runner import run_fill_job
from app.pipeline.prepare import estimate_prepare, prepare_numbers
from app.pipeline.path_runner import run_build_path_job
from app.pipeline.resolve_runner import run_resolve_job
from app.pipeline.run_runner import run_roadmap_job
from app.pipeline.runner import run_generate_job
from app.schemas.curated_view import CuratedOverview, StageView
from app.schemas.profile import Intake, ProfilerQuestions
from app.schemas.path import PathView
from app.schemas.progress import ProgressSaved, ProgressUpdate, RoadmapList
from app.schemas.roadmaps import BuildPathRequest, FillGapsRequest, PrepareEstimate, ResolveRequest, RoadmapCreated, RoadmapView
from app import quota
from app.api.throttle import rate_limit

router = APIRouter(prefix="/roadmaps", tags=["roadmaps"])


def _not_visible(viewer_id: str | None) -> HTTPException:
    """What to answer when a roadmap is not readable by this caller: 'sign in' for an anonymous visitor, 'not found' for a signed-in one."""
    if viewer_id is None:
        return HTTPException(status_code=401, detail="Please sign in to open this roadmap.", headers={"WWW-Authenticate": "Bearer"})
    return HTTPException(status_code=404, detail="Roadmap not found.")


@router.post("/profile", response_model=ProfilerQuestions, dependencies=[Depends(rate_limit("job"))])
async def profile_questions(
    intake: Intake,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    _user_id: str = Depends(invited_user_id),            # sign-in required: strangers must not use our server as a free LLM proxy
) -> ProfilerQuestions:
    """Step 1 of the intake: the profiler's first pass (one cheap call). Stores nothing: no roadmap or job exists until POST /roadmaps."""
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    try:
        extra = {"planner": True} if get_settings().new_planner else {}       # the longer planner has its own version of this prompt
        result = await profiler.ask_questions(intake, provider=provider, api_key=x_llm_key, **extra)
    except LLMError as err:
        status = 429 if err.kind == "quota_exhausted" else 400
        raise HTTPException(status_code=status, detail=str(err).replace(x_llm_key, "[key]")) from None
    return result.value


@router.post("", status_code=202, response_model=RoadmapCreated, dependencies=[Depends(rate_limit("job"))])
async def create_roadmap(
    intake: Intake,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapCreated:
    """Create the roadmap and its job, start the pipeline in the background, return the ids."""
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    async with session.begin():
        await quota.admit(session, user_id, "roadmap")
        roadmap_id, job_id = await repo.create_roadmap_and_job(session, user_id, intake)
    background.add_task(
        run_generate_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id,
        intake=intake, provider=provider, api_key=x_llm_key,
    )
    return RoadmapCreated(roadmap_id=roadmap_id, job_id=job_id)


@router.get("", response_model=RoadmapList, dependencies=[Depends(rate_limit("read"))])
async def list_my_roadmaps(user_id: str = Depends(current_user_id), session: AsyncSession = Depends(get_session)) -> RoadmapList:
    """The current learner's roadmaps, newest first, with topic, date, status, prepared modules and progress. Empty list = none yet."""
    return RoadmapList(roadmaps=await progress_repo.list_roadmaps(session, user_id))


@router.put("/{roadmap_id}/progress/{concept_id}", response_model=ProgressSaved, dependencies=[Depends(rate_limit("read"))])
async def set_progress(
    roadmap_id: UUID,
    concept_id: UUID,
    body: ProgressUpdate,
    user_id: str = Depends(current_user_id),
    session: AsyncSession = Depends(get_session),
) -> ProgressSaved:
    """Mark one concept done (`{"done": true}`) or not done. Repeating the same request is harmless. The answer carries the roadmap's new totals."""
    saved = await progress_repo.set_done(session, roadmap_id, concept_id, user_id, body.done)
    if saved is None:
        raise HTTPException(status_code=404, detail="Concept not found in this roadmap.")
    await session.commit()
    return saved


@router.get("/{roadmap_id}", response_model=RoadmapView, dependencies=[Depends(rate_limit("read"))])
async def get_roadmap(
    roadmap_id: UUID,
    viewer_id: str | None = Depends(optional_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapView:
    """The roadmap for its owner, or the public sample for anybody. Anything else: 401 if nobody is signed in, otherwise 404 (the same answer as for a
    roadmap that does not exist, so a stranger learns nothing)."""
    roadmap = await repo.load_roadmap(session, roadmap_id, viewer_id)
    if roadmap is None:
        raise _not_visible(viewer_id)
    return roadmap


@router.get("/{roadmap_id}/stages", response_model=CuratedOverview, dependencies=[Depends(rate_limit("read"))])
async def get_stages(
    roadmap_id: UUID,
    viewer_id: str | None = Depends(optional_user_id),
    session: AsyncSession = Depends(get_session),
) -> CuratedOverview:
    """Stages and modules (no concept text) of a curated roadmap, for its owner or, when it is a public sample, for anybody; or of the
    viewer's own roadmap built subject by subject."""
    overview = (await curated_view_repo.load_overview(session, roadmap_id, viewer_id)
                or await stage_view_repo.load_overview(session, roadmap_id, viewer_id))
    if overview is None:
        raise _not_visible(viewer_id)
    return overview


@router.get("/{roadmap_id}/stages/{stage_id}", response_model=StageView, dependencies=[Depends(rate_limit("read"))])
async def get_stage(
    roadmap_id: UUID,
    stage_id: str,
    viewer_id: str | None = Depends(optional_user_id),
    session: AsyncSession = Depends(get_session),
) -> StageView:
    """One stage: modules, concepts, study steps, and the prerequisites that cross into other stages."""
    stage = (await curated_view_repo.load_stage(session, roadmap_id, stage_id, viewer_id)
             or await stage_view_repo.load_stage(session, roadmap_id, stage_id, viewer_id))
    if stage is None:
        raise _not_visible(viewer_id)
    return stage


@router.post("/{roadmap_id}/resolve", status_code=202, response_model=RoadmapCreated, dependencies=[Depends(rate_limit("job"))])
async def resolve_module(
    roadmap_id: UUID,
    body: ResolveRequest,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapCreated:
    """Start a `resolve_module` job: find videos and attach timestamped segments to the module's concepts.
    Posting the same request again after a failure resumes from the cache."""
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    await require_writable(session, roadmap_id, user_id)
    if not await repo.module_exists(session, roadmap_id, user_id, body.module_id):
        raise HTTPException(status_code=404, detail="Module not found in this roadmap.")
    if await repo.is_prepared_by_core(session, module_id=body.module_id):
        raise HTTPException(status_code=409, detail=repo.PREPARED_ALREADY)
    if await repo.has_active_job(session, roadmap_id, besides_builds=True):
        raise HTTPException(status_code=409, detail="Another job for this roadmap is still running.")
    await quota.admit(session, user_id, "resolve_module")
    job_id = await repo.create_resolve_job(session, roadmap_id, user_id, module_id=body.module_id)
    await session.commit()
    background.add_task(
        run_resolve_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, module_id=body.module_id,
        provider=provider, api_key=x_llm_key,
    )
    return RoadmapCreated(roadmap_id=roadmap_id, job_id=job_id)


@router.post("/{roadmap_id}/path", status_code=202, response_model=RoadmapCreated, dependencies=[Depends(rate_limit("job"))])
async def start_build_path(
    roadmap_id: UUID,
    body: BuildPathRequest,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapCreated:
    """Start a `build_path` job for one module that has been resolved: pick the segments to watch (set cover), then the educator writes
    the "why next" lines and may veto a weak segment. Safe to repeat: it rebuilds from the saved candidates."""
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    await require_writable(session, roadmap_id, user_id)
    if not await repo.module_exists(session, roadmap_id, user_id, body.module_id):
        raise HTTPException(status_code=404, detail="Module not found in this roadmap.")
    if await repo.is_prepared_by_core(session, module_id=body.module_id):
        raise HTTPException(status_code=409, detail=repo.PREPARED_ALREADY)
    if await repo.has_active_job(session, roadmap_id, besides_builds=True):
        raise HTTPException(status_code=409, detail="Another job for this roadmap is still running.")
    await quota.admit(session, user_id, "build_path")
    job_id = await repo.create_build_job(session, roadmap_id, user_id, module_id=body.module_id)
    await session.commit()
    background.add_task(
        run_build_path_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, module_id=body.module_id,
        provider=provider, api_key=x_llm_key,
    )
    return RoadmapCreated(roadmap_id=roadmap_id, job_id=job_id)


@router.post("/{roadmap_id}/run", status_code=202, response_model=RoadmapCreated, dependencies=[Depends(rate_limit("job"))])
async def start_run(
    roadmap_id: UUID,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapCreated:
    """Start the whole run for a PLANNED roadmap (POST /roadmaps has finished): for each module find videos, fill gaps and build the path,
    then review the whole path (max 2 rounds). Safe to send again after a failure or a server restart: finished work is skipped."""
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    await require_writable(session, roadmap_id, user_id)
    if not await repo.module_ids(session, str(roadmap_id), user_id):
        raise HTTPException(status_code=404, detail="Roadmap not found, or it has no modules yet (plan it first with POST /roadmaps).")
    if await repo.has_active_job(session, roadmap_id):
        raise HTTPException(status_code=409, detail="Another job for this roadmap is still running.")
    await quota.admit(session, user_id, "run_roadmap")
    job_id = await repo.create_fill_job(session, roadmap_id, user_id, kind="run_roadmap")
    await session.commit()
    background.add_task(run_roadmap_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, provider=provider, api_key=x_llm_key)
    return RoadmapCreated(roadmap_id=roadmap_id, job_id=job_id)


@router.get("/{roadmap_id}/prepare_estimate", response_model=PrepareEstimate, dependencies=[Depends(rate_limit("read"))])
async def prepare_estimate(
    roadmap_id: UUID, module_id: UUID, user_id: str = Depends(invited_user_id), session: AsyncSession = Depends(get_session),
) -> PrepareEstimate:
    """What "Prepare this module" can cost at most (Supadata credits) and what is left of the roadmap and monthly budgets. Starts nothing."""
    await require_writable(session, roadmap_id, user_id)
    if not await repo.module_exists(session, roadmap_id, user_id, module_id):
        raise HTTPException(status_code=404, detail="Module not found in this roadmap.")
    if await repo.is_prepared_by_core(session, module_id=module_id):
        raise HTTPException(status_code=409, detail=repo.PREPARED_ALREADY)
    numbers = await prepare_numbers(session, str(roadmap_id), str(module_id), user_id)
    return estimate_prepare(limits=get_limits(), **numbers)


@router.post("/{roadmap_id}/prepare", status_code=202, response_model=RoadmapCreated, dependencies=[Depends(rate_limit("job"))])
async def prepare_module(
    roadmap_id: UUID,
    body: BuildPathRequest,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapCreated:
    """The learner pressed "Prepare this module": one job that resolves, fills gaps and builds the path for that one module (lazy resolution).
    Same credit caps as every other job; safe to repeat (finished steps are skipped)."""
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    await require_writable(session, roadmap_id, user_id)
    if not await repo.module_exists(session, roadmap_id, user_id, body.module_id):
        raise HTTPException(status_code=404, detail="Module not found in this roadmap.")
    if await repo.is_prepared_by_core(session, module_id=body.module_id):
        raise HTTPException(status_code=409, detail=repo.PREPARED_ALREADY)
    if await repo.has_active_job(session, roadmap_id, besides_builds=True):
        raise HTTPException(status_code=409, detail="Another job for this roadmap is still running.")
    await quota.admit(session, user_id, "run_roadmap")
    job_id = await repo.create_fill_job(session, roadmap_id, user_id, kind="run_roadmap", module_id=body.module_id)
    await session.commit()
    background.add_task(run_roadmap_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, provider=provider, api_key=x_llm_key,
                        module_id=body.module_id)
    return RoadmapCreated(roadmap_id=roadmap_id, job_id=job_id)


@router.post("/{roadmap_id}/fill_gaps", status_code=202, response_model=RoadmapCreated, dependencies=[Depends(rate_limit("job"))])
async def start_fill_gaps(
    roadmap_id: UUID,
    body: FillGapsRequest,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapCreated:
    """Start a `fill_gaps` job: for each concept of the module that has no video, try the cached library, web articles, a YouTube search
    with one transcript, and finally a labelled note. Concepts that already have a fallback are skipped."""
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    await require_writable(session, roadmap_id, user_id)
    if not await repo.module_exists(session, roadmap_id, user_id, body.module_id):
        raise HTTPException(status_code=404, detail="Module not found in this roadmap.")
    if await repo.is_prepared_by_core(session, module_id=body.module_id):
        raise HTTPException(status_code=409, detail=repo.PREPARED_ALREADY)
    if await repo.has_active_job(session, roadmap_id):
        raise HTTPException(status_code=409, detail="Another job for this roadmap is still running.")
    await quota.admit(session, user_id, "fill_gaps")
    job_id = await repo.create_fill_job(session, roadmap_id, user_id, module_id=body.module_id)
    await session.commit()
    background.add_task(run_fill_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, module_id=body.module_id,
                        provider=provider, api_key=x_llm_key)
    return RoadmapCreated(roadmap_id=roadmap_id, job_id=job_id)


@router.get("/{roadmap_id}/path", response_model=PathView, dependencies=[Depends(rate_limit("read"))])
async def get_path(
    roadmap_id: UUID,
    module_id: UUID | None = None,
    viewer_id: str | None = Depends(optional_user_id),
    session: AsyncSession = Depends(get_session),
) -> PathView:
    """The ordered study path (optionally one module): per step the segments to watch (video, start-end, score, the judge's one-sentence
    summary), follow-ups, gap flag, the educator's line, and any segment the educator vetoed with its reason."""
    path = await path_repo.load_path(session, roadmap_id, viewer_id, module_id)
    if path is None:
        raise _not_visible(viewer_id)
    return path
