"""
curated_view.py - what the two read routes of a curated roadmap return: the overview (stages and modules) and one stage.

Why this file exists:
- A curated roadmap is large (hundreds of concepts), so the screens do not take it in one piece like a generated one. They take the overview
  first (stages, their modules, which concepts each holds) and then one stage at a time.
- Its videos were chosen by a person, so they carry no score, coverage or clarity. Reusing `PathSegment` would mean inventing those numbers,
  which is why these shapes are separate.

The overview lists concept ids, not counts: the screen counts the ticked ones itself, so a tick shows at once on every level.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.graph import Depth
from app.schemas.path import VideoInfo
from app.schemas.progress import ProgressSummary
from app.schemas.roadmaps import RoadmapView


class OverviewModule(BaseModel):
    id: UUID
    title: str
    position: int
    concept_ids: list[UUID]


class OverviewStage(BaseModel):
    id: str                        # the stage's id in the file
    title: str
    modules: list[OverviewModule]


class ModuleLink(BaseModel):
    """Some concept of `target` needs some concept of `source` first."""

    source: UUID
    target: UUID


class CuratedOverview(BaseModel):
    id: UUID
    title: str
    topics: list[str]
    is_sample: bool = False
    stages: list[OverviewStage]
    links: list[ModuleLink]
    progress: ProgressSummary = Field(default_factory=ProgressSummary)


class CuratedSegment(BaseModel):
    youtube_id: str
    start_s: int
    end_s: int
    role: Literal["primary", "follow_up"]
    ref: str
    summary: str
    whole: bool = False            # True = the whole video, so no start and end are shown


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

    concept_slug: str                              # the concept in this stage
    direction: Literal["needs", "unlocks"]
    slug: str                                      # the concept in the other stage
    title: str
    module_id: UUID
    module_title: str
    stage_id: str
    stage_title: str


class StageView(BaseModel):
    stage_id: str
    title: str
    roadmap: RoadmapView                           # this stage's modules, concepts and edges; `progress` is the whole roadmap's
    steps: list[CuratedStep]
    outside: list[OutsideLink]
