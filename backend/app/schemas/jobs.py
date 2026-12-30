"""Data models for jobs."""
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

JobKind = Literal["generate", "resolve_module", "regenerate_node", "build_path", "run_roadmap", "fill_gaps", "build_stages", "project_questions", "write_notes"]
JobState = Literal["queued", "running", "needs_key", "done", "failed"]


class LatestJob(BaseModel):
    """The newest job of one roadmap, sent with the roadmap so any page (new tab, other device) can find work in progress or one that stopped."""

    id: UUID
    kind: JobKind
    status: JobState
    stage: str | None = None
    module_id: UUID | None = None
    concept_id: UUID | None = None
    updated_at: datetime


class JobStatus(BaseModel):
    id: UUID
    roadmap_id: UUID
    kind: JobKind
    status: JobState
    stage: str | None = Field(default=None, description="Which agent is working, e.g. 'architect'")
    counts: dict[str, Any] = Field(default_factory=dict, description="Progress numbers, e.g. {'concepts': 24}; fill_gaps adds 'outcomes' {slug: stage}")
    error: str | None = None
    error_kind: str | None = Field(
        default=None, description="Machine-readable cause: 'timeout', 'quota_exhausted', 'deadline', 'auth'..."
    )
    created_at: datetime
    updated_at: datetime