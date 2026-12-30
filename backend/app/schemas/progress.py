"""Data models for progress."""
from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.jobs import LatestJob


def percent_of(done: int, total: int) -> int:
    if total <= 0:
        return 0
    return min(100, max(0, done) * 100 // total)


class ProgressUpdate(BaseModel):
    """Body of PUT /roadmaps/{id}/progress/{concept_id}."""

    done: bool


class ProgressSummary(BaseModel):
    """How far one learner is through one roadmap. `done_concept_ids` lets the graph and the path mark each concept."""

    done: int = 0
    total: int = 0
    percent: int = 0
    done_concept_ids: list[UUID] = Field(default_factory=list)


def summarize(total: int, done_ids: Iterable[UUID]) -> ProgressSummary:
    unique = sorted(set(done_ids), key=str)
    return ProgressSummary(done=len(unique), total=total, percent=percent_of(len(unique), total), done_concept_ids=unique)


class ProgressSaved(BaseModel):
    """Answer to the PUT: what was saved, and the roadmap's new totals so the screen can update its counters without another request."""

    concept_id: UUID
    done: bool
    updated_at: datetime
    progress: ProgressSummary


class RoadmapListItem(BaseModel):
    """One row of the "My roadmaps" page."""

    id: UUID
    title: str
    topics: list[str]
    status: str
    created_at: datetime
    modules: int
    prepared_modules: int
    concepts: int
    done: int
    percent: int
    latest_job: LatestJob | None = None
    curated: bool = False


class RoadmapList(BaseModel):
    roadmaps: list[RoadmapListItem]
