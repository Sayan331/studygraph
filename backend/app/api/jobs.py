"""
jobs.py - GET /jobs/{id}: how far a background job has got.

Why this file exists:
- The frontend polls this every few seconds after POST /roadmaps. It returns the status
  (queued/running/needs_key/done/failed), the stage (profiler, market_analyst, architect, saving, done),
  progress counts, and, for a failed job, `error_kind` (e.g. 'deadline', 'quota_exhausted', 'auth') with
  a safe message.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user_id
from app.db import repo
from app.db.session import get_session
from app.schemas.jobs import JobStatus

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobStatus)
async def get_job(
    job_id: UUID,
    user_id: str = Depends(current_user_id),
    session: AsyncSession = Depends(get_session),
) -> JobStatus:
    job = await repo.get_job(session, job_id, user_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job
