"""
progress.py - data shapes for learner progress: the PUT answer, the summary shown with a roadmap or path, and the "My roadmaps" list.

Why this file exists:
- One place says what "progress" looks like on the wire. It lives in the existing `progress` table (001_init.sql, one row per user + concept,
  `segment_ref = ''` meaning "the whole concept"), so this needs no schema change.
- `percent_of` is the ONE place a percentage is computed (code computes). It rounds DOWN, so a roadmap never shows 100% until every
  single concept is done.
"""
from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.jobs import LatestJob


def percent_of(done: int, total: int) -> int:
    """Whole percent done, rounded down; 0 when there is nothing to do yet (an empty or failed roadmap)."""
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
    """Build the summary from the roadmap's concept count and the ids marked done (repeats are counted once)."""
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
    status: str                 # draft | planning | resolving | ready | failed
    created_at: datetime
    modules: int                # how many modules the roadmap has
    prepared_modules: int       # modules whose every step has its path built (videos or articles attached)
    concepts: int
    done: int                   # concepts the learner marked done
    percent: int                # done / concepts, rounded down, computed by percent_of
    latest_job: LatestJob | None = None
    curated: bool = False       # imported from a hand-written file: opened on its own screens


class RoadmapList(BaseModel):
    roadmaps: list[RoadmapListItem]
