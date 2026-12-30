"""Data models for my data."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class StoredProject(BaseModel):
    """One project kept under a row: its short quotes (`findings`), its questions and answers, and the reasons the learner typed."""

    id: UUID
    name: str
    kind: Literal["repo", "description"]
    findings: int
    questions: int
    reasons: int


class StoredRoadmap(BaseModel):
    """One roadmap that still has content. `kept` is empty when it may be deleted; otherwise why it may not."""

    id: UUID
    title: str
    created_at: datetime
    kept: Literal["", "public", "curated"]
    modules: int
    concepts: int
    ticks: int
    jobs: int
    study_profile: bool
    resources: bool
    is_project: bool = False
    projects: list[StoredProject] = []
    form: bool = False


class MyData(BaseModel):
    can_delete: bool
    roadmaps: list[StoredRoadmap]
    other_ticks: int
    deleted: int


class Erased(BaseModel):
    roadmaps: int
