"""
jobs.py - GET /jobs/{id}: how far a background job has got.

Why this file exists:
- The frontend polls this every few seconds after POST /roadmaps. It returns the status
  (queued/running/needs_key/done/failed), the stage (profiler, market_analyst, architect, saving, done),
  progress counts, and, for a failed job, `error_kind` (e.g. 'deadline', 'quota_exhausted', 'auth') with
  a safe message.
- POST /jobs/{id}/retry restarts a failed (or needs_key) PLANNING job: it makes a NEW job for the same roadmap
  that reuses the saved intake, profile, outline and finished modules and builds only what is missing.
  The learner sends their key again (same headers as POST /roadmaps); it is never stored.
- Only planning can be retried, and only while the roadmap has nothing to lose: planning replaces every
  concept, and prepared modules, videos and ticks would be deleted with them. Other jobs (prepare a module,
  find a video) are started again from their own routes, which keep finished work.
"""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import require_writable
from app.api.deps import current_user_id, invited_user_id
from app.db import repo
from app.db.session import get_session
from app.llm.gateway import load_models
from app.pipeline.runner import run_generate_job
from app.schemas.jobs import JobStatus
from app.schemas.roadmaps import RoadmapCreated
from app import quota
from app.api.throttle import rate_limit

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobStatus, dependencies=[Depends(rate_limit("read"))])
async def get_job(
    job_id: UUID,
    user_id: str = Depends(current_user_id),
    session: AsyncSession = Depends(get_session),
) -> JobStatus:
    job = await repo.get_job(session, job_id, user_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@router.post("/{job_id}/retry", status_code=202, response_model=RoadmapCreated, dependencies=[Depends(rate_limit("job"))])
async def retry_job(
    job_id: UUID,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapCreated:
    """Start a new job that resumes the roadmap of a failed job."""
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    old = await repo.get_job(session, job_id, user_id)
    if old is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    await require_writable(session, old.roadmap_id, user_id)           # the public sample is read-only, even for its owner
    if old.status not in ("failed", "needs_key"):
        raise HTTPException(status_code=409, detail=f"Only a failed job can be retried (this one is {old.status}).")
    if old.kind != "generate":
        raise HTTPException(status_code=409, detail='Only planning a roadmap can be retried. To try this again, open the roadmap and start it '
                                                    'from there (for a module: "Prepare this module").')
    if await repo.has_saved_work(session, old.roadmap_id):
        raise HTTPException(status_code=409, detail="This roadmap already has prepared modules or ticked concepts, so planning it again "
                                                    "would delete them. Nothing was changed.")
    saved = await repo.load_resume_state(session, old.roadmap_id, user_id)
    if saved is None or saved.intake is None:
        raise HTTPException(status_code=409, detail="This roadmap has no saved intake, so it cannot be retried.")
    # The reads above already opened this session's transaction, so commit the writes explicitly.
    if await repo.has_active_job(session, old.roadmap_id):
        raise HTTPException(status_code=409, detail="Another job for this roadmap is still running.")
    await quota.admit(session, user_id, "retry")
    new_job_id = await repo.create_job(session, old.roadmap_id, user_id)
    await repo.set_roadmap_status(session, old.roadmap_id, "planning")
    await session.commit()
    background.add_task(
        run_generate_job, job_id=new_job_id, roadmap_id=old.roadmap_id, user_id=user_id,
        provider=provider, api_key=x_llm_key, resume=True,
    )
    return RoadmapCreated(roadmap_id=old.roadmap_id, job_id=new_job_id)
