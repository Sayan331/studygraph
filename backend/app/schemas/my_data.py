"""
my_data.py - the shapes of the "My data" answers: what is stored for a learner, and what a delete removed.
"""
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
    ticks: int                    # the caller's own done marks
    jobs: int
    study_profile: bool
    resources: bool               # videos or articles are attached
    is_project: bool = False      # the row only holds a project added on its own
    projects: list[StoredProject] = []
    form: bool = False            # the subjects chosen on the form, with the words quoted as their reasons


class MyData(BaseModel):
    can_delete: bool              # False until the database has what deleting needs
    roadmaps: list[StoredRoadmap]
    other_ticks: int              # the caller's done marks on other people's public roadmaps
    deleted: int                  # roadmaps already deleted: only dates and counts are left


class Erased(BaseModel):
    roadmaps: int                 # how many roadmaps were emptied by this request
