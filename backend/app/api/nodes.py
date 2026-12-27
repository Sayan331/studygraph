"""
nodes.py - POST /nodes/{concept_id}/regenerate.

Why this file exists: the learner can ask StudyGraph to try again for ONE concept that has no video: look in the shared library again, then
search the web, then YouTube, and finally write a labelled note. It is the `fill_gaps` job restricted to one concept with `refill=True`
(an old article or note is replaced). A concept that already has a video is refused (409): it is not a gap, and the stored video segments
must not be overwritten by a retry.
"""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import require_writable
from app.api.deps import invited_user_id
from app.db import repo
from app.db.session import get_session
from app.llm.gateway import load_models
from app.pipeline.fill_runner import run_fill_job
from app.schemas.roadmaps import RoadmapCreated
from app import quota
from app.api.throttle import rate_limit

router = APIRouter(prefix="/nodes", tags=["nodes"])


@router.post("/{concept_id}/regenerate", status_code=202, response_model=RoadmapCreated, dependencies=[Depends(rate_limit("job"))])
async def regenerate_node(
    concept_id: UUID,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(get_session),
) -> RoadmapCreated:
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    owning_roadmap = await repo.roadmap_of_concept(session, concept_id)
    if owning_roadmap is None:
        raise HTTPException(status_code=404, detail="Concept not found.")
    await require_writable(session, owning_roadmap, user_id)            # 404 if not theirs, 403 for the read-only sample
    where = await repo.concept_location(session, concept_id, user_id)
    if where is None:
        raise HTTPException(status_code=404, detail="Concept not found.")
    roadmap_id, module_id, has_video = where
    if has_video:
        raise HTTPException(status_code=409, detail="This concept already has a video; only concepts without one can be regenerated.")
    if await repo.is_prepared_by_core(session, concept_id=concept_id):
        raise HTTPException(status_code=409, detail=repo.PREPARED_ALREADY)
    if await repo.has_active_job(session, roadmap_id):
        raise HTTPException(status_code=409, detail="Another job for this roadmap is still running.")
    await quota.admit(session, user_id, "regenerate_node")
    job_id = await repo.create_fill_job(session, roadmap_id, user_id, kind="regenerate_node", module_id=module_id, concept_id=concept_id)
    await session.commit()
    background.add_task(run_fill_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, module_id=module_id, provider=provider,
                        api_key=x_llm_key, refill=True, only_concept_ids={str(concept_id)})
    return RoadmapCreated(roadmap_id=roadmap_id, job_id=job_id)
