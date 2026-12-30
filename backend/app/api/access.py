"""API helpers for access."""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repo

NOT_FOUND = "Roadmap not found."
SAMPLE_READ_ONLY = "The sample roadmap is read-only. Build your own roadmap to prepare modules and find videos."
CURATED_READ_ONLY = "This roadmap is read-only: nothing is prepared or searched on it."


async def require_writable(session: AsyncSession, roadmap_id: UUID, user_id: str) -> None:
    access = await repo.roadmap_access(session, roadmap_id, user_id)
    if access is None or access.is_project:                                 # A project row does not grant roadmap access.
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if access.is_curated:                                                   # Check curated access before public sample access.
        raise HTTPException(status_code=403, detail=CURATED_READ_ONLY)
    if access.is_sample:
        raise HTTPException(status_code=403, detail=SAMPLE_READ_ONLY)
