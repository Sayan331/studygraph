"""API helpers for my data."""
import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import quota
from app.api.deps import current_user_id
from app.api.throttle import rate_limit
from app.db import erase_repo
from app.db.session import get_session
from app.schemas.my_data import Erased, MyData, StoredRoadmap

router = APIRouter(tags=["my data"])
log = logging.getLogger("studygraph.erase")

FAILED = "Deleting did not finish. Reload this page to see what is still stored."


@router.get("/me/data", response_model=MyData, dependencies=[Depends(rate_limit("read"))])
async def my_data(user_id: str = Depends(current_user_id), session: AsyncSession = Depends(get_session)) -> MyData:
    """What is stored for the caller, roadmap by roadmap."""
    can_delete = await erase_repo.is_ready(session)
    rows, other_ticks, deleted = await erase_repo.stored(session, user_id)
    roadmaps = [StoredRoadmap(kept="curated" if r["curated"] else "public" if r["is_sample"] else "",
                              **{k: v for k, v in r.items() if k not in ("curated", "is_sample")}) for r in rows]
    return MyData(can_delete=can_delete, roadmaps=roadmaps, other_ticks=other_ticks, deleted=deleted)


async def _delete(session: AsyncSession, work: Callable[[], Awaitable[int]]) -> Erased:
    try:
        async with session.begin():
            return Erased(roadmaps=await work())
    except erase_repo.Refused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    except Exception as exc:          # Log only the error type; database messages may contain private content.
        log.error("delete failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail=FAILED) from None


@router.delete("/roadmaps/{roadmap_id}/content", response_model=Erased, dependencies=[Depends(rate_limit("read"))])
async def delete_roadmap_content(
    roadmap_id: UUID, user_id: str = Depends(current_user_id), session: AsyncSession = Depends(get_session),
) -> Erased:
    """Delete everything one roadmap holds. Its row stays, empty, so the daily limits still count it."""
    return await _delete(session, lambda: erase_repo.erase_roadmap(session, user_id, roadmap_id, quota.stuck_minutes()))


@router.delete("/me/data", response_model=Erased, dependencies=[Depends(rate_limit("read"))])
async def delete_everything(user_id: str = Depends(current_user_id), session: AsyncSession = Depends(get_session)) -> Erased:
    """Delete the content of all the caller's roadmaps, their ticks and their settings."""
    return await _delete(session, lambda: erase_repo.erase_everything(session, user_id, quota.stuck_minutes()))
