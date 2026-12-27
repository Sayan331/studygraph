"""
access.py - the one place that decides whether a caller may CHANGE a roadmap (routes call this before they start any work).

Why this file exists:
- Every route that writes roadmap content or spends quota (resolve, path, run, prepare, fill_gaps, regenerate, retry) must apply the same two rules:
  1. a roadmap that is not yours does not exist as far as you can tell: 404 (never 403, which would confirm it exists);
  2. the public sample is read-only for EVERYONE, even its owner: 403. It can only change through our own scripts.
  3. a curated roadmap (imported from a file) is the same: no agent runs on it, only the importer changes it.
  Writing the rules once means no route can forget one (and tests/test_route_access.py checks every route).
- Reading is different (the sample is public) and lives in the repo functions `load_roadmap` / `load_path`, which return nothing for strangers.
"""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repo

NOT_FOUND = "Roadmap not found."
SAMPLE_READ_ONLY = "The sample roadmap is read-only. Build your own roadmap to prepare modules and find videos."
CURATED_READ_ONLY = "This roadmap is read-only: nothing is prepared or searched on it."


async def require_writable(session: AsyncSession, roadmap_id: UUID, user_id: str) -> None:
    """Returns if `user_id` may change this roadmap; raises 404 (not theirs / missing) or 403 (the sample, or a curated roadmap)."""
    access = await repo.roadmap_access(session, roadmap_id, user_id)
    if access is None or access.is_project:                                 # a project's own row is not a roadmap
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if access.is_curated:                                                   # before the sample: a public curated roadmap is not "the sample"
        raise HTTPException(status_code=403, detail=CURATED_READ_ONLY)
    if access.is_sample:
        raise HTTPException(status_code=403, detail=SAMPLE_READ_ONLY)
