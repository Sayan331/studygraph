"""
jobs.py - data shape for a background job's status.

Why this file exists:
- GET /jobs/{id} returns this; the frontend polls it every few seconds for the progress screen.
- The allowed values for kind and status match the CHECK rules on the jobs table in
  001_init.sql. If one changes, change the other too.
"""
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

JobKind = Literal["generate", "resolve_module", "regenerate_node", "build_path", "run_roadmap", "fill_gaps"]
JobState = Literal["queued", "running", "needs_key", "done", "failed"]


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