"""Data models for curated view."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.curated import PracticeItem, Source
from app.schemas.graph import Depth
from app.schemas.path import CuratedSegment, PathStepView, VideoInfo
from app.schemas.progress import ProgressSummary
from app.schemas.roadmaps import RoadmapView


class StudyTime(BaseModel):
    video_minutes: int = 0
    practice_minutes: int = 0
    articles: int = 0


class OverviewModule(BaseModel):
    id: UUID
    title: str
    position: int
    concept_ids: list[UUID]
    interview_ids: list[UUID] = Field(default_factory=list)


class OverviewStage(BaseModel):
    id: str
    title: str
    modules: list[OverviewModule]
    state: Literal["waiting", "planning", "ready", "paused", "failed"] = "ready"
    unwritten: int = 0
    notes_error: str = ""
    outcome: str = ""
    author_hours: float | None = None
    project: PracticeItem | None = None
    time: StudyTime = Field(default_factory=StudyTime)
    interview_time: StudyTime = Field(default_factory=StudyTime)


class ModuleLink(BaseModel):
    """Some concept of `target` needs some concept of `source` first."""

    source: UUID
    target: UUID


class CuratedOverview(BaseModel):
    id: UUID
    title: str
    topics: list[str]
    is_sample: bool = False
    built: bool = False
    stages: list[OverviewStage]
    links: list[ModuleLink]
    sources: list[Source] = Field(default_factory=list)
    sources_note: str = ""
    author_hours: float | None = None
    time: StudyTime = Field(default_factory=StudyTime)
    interview_time: StudyTime = Field(default_factory=StudyTime)
    progress: ProgressSummary = Field(default_factory=ProgressSummary)


class CuratedExtra(BaseModel):
    """An article, or the note written for this roadmap."""

    kind: Literal["article", "note"]
    title: str
    url: str = ""
    domain: str = ""
    section: str = ""
    summary: str = ""


class CuratedStep(BaseModel):
    position: int
    concept_id: UUID
    concept_slug: str
    concept_title: str
    module_id: UUID
    level: Depth
    est_minutes: int | None = None
    gap: bool
    built: bool = True
    done: bool = False
    why_next: str = ""
    watch_minutes: float = 0.0
    study_minutes: int = 0
    time_is_estimate: bool = False
    time_label: str = ""
    time_note: str = ""
    segments: list[CuratedSegment] = Field(default_factory=list)
    fallback: list[CuratedExtra] = Field(default_factory=list)
    videos: dict[str, VideoInfo] = Field(default_factory=dict)


class OutsideLink(BaseModel):
    """A prerequisite that crosses a stage's edge, seen from the concept inside the stage being shown."""

    concept_slug: str
    direction: Literal["needs", "unlocks"]
    slug: str
    title: str
    module_id: UUID
    module_title: str
    stage_id: str
    stage_title: str
    interview_first: bool = False


class ConceptExtra(BaseModel):
    """What a curated concept has beyond a generated one (kept out of ConceptView so generated roadmaps are untouched)."""

    priority: Literal["must", "good", "optional"] | None = None
    interview_first: bool = False
    practice: list[PracticeItem] = Field(default_factory=list)


class StageView(BaseModel):
    stage_id: str
    title: str
    roadmap: RoadmapView
    steps: list[PathStepView] | list[CuratedStep]
    outside: list[OutsideLink]
    extras: dict[str, ConceptExtra] = Field(default_factory=dict)
