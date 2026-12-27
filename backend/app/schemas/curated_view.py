"""
curated_view.py - what the two stage routes return: the overview (stages and modules) and one stage. Used by a curated roadmap and by a
roadmap built subject by subject.

Why this file exists:
- A curated roadmap is large (hundreds of concepts), so the screens do not take it in one piece like a generated one. They take the overview
  first (stages, their modules, which concepts each holds) and then one stage at a time.
- Its videos were chosen by a person, so they carry no score, coverage or clarity. Reusing `PathSegment` would mean inventing those numbers,
  which is why these shapes are separate.

The overview lists concept ids, not counts: the screen counts the ticked ones itself, so a tick shows at once on every level. It also says which
ids are marked "Interview first", so the screen can switch between that list and the full roadmap without asking the server again.

Hours are computed in code (algorithms/curated_view.py) from what is stored: the running time of the chosen videos and the file's practice
minutes. How long an article takes to read is not known, so the articles are only counted. The author's own estimate is kept apart.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.curated import PracticeItem, Source
from app.schemas.graph import Depth
from app.schemas.path import CuratedSegment, PathStepView, VideoInfo
from app.schemas.progress import ProgressSummary
from app.schemas.roadmaps import RoadmapView


class StudyTime(BaseModel):
    video_minutes: int = 0             # running time of the chosen videos; a stretch used by several concepts counts once
    practice_minutes: int = 0          # the file's practice minutes (and, for the full roadmap, the stage projects)
    articles: int = 0                  # how many articles there are to read; their time is not counted


class OverviewModule(BaseModel):
    id: UUID
    title: str
    position: int
    concept_ids: list[UUID]
    interview_ids: list[UUID] = Field(default_factory=list)     # those of concept_ids marked "Interview first"


class OverviewStage(BaseModel):
    id: str                        # the stage's id in the file
    title: str
    modules: list[OverviewModule]
    state: Literal["waiting", "planning", "ready", "paused", "failed"] = "ready"      # a built roadmap's stages fill one by one
    unwritten: int = 0             # built roadmaps: topics of this stage whose notes are not written yet
    notes_error: str = ""          # why the newest try to write them failed
    outcome: str = ""
    author_hours: float | None = None           # the author's estimate for this stage, including reading and revision
    project: PracticeItem | None = None
    time: StudyTime = Field(default_factory=StudyTime)                  # project included
    interview_time: StudyTime = Field(default_factory=StudyTime)        # the marked concepts only, no project


class ModuleLink(BaseModel):
    """Some concept of `target` needs some concept of `source` first."""

    source: UUID
    target: UUID


class CuratedOverview(BaseModel):
    id: UUID
    title: str
    topics: list[str]
    is_sample: bool = False
    built: bool = False                # built with the subject form (its stages can be waiting), not curated
    stages: list[OverviewStage]
    links: list[ModuleLink]
    sources: list[Source] = Field(default_factory=list)                 # what the author built the roadmap from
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

    concept_slug: str                              # the concept in this stage
    direction: Literal["needs", "unlocks"]
    slug: str                                      # the concept in the other stage
    title: str
    module_id: UUID
    module_title: str
    stage_id: str
    stage_title: str
    interview_first: bool = False                  # whether the concept in the other stage is in the "Interview first" list


class ConceptExtra(BaseModel):
    """What a curated concept has beyond a generated one (kept out of ConceptView so generated roadmaps are untouched)."""

    priority: Literal["must", "good", "optional"] | None = None
    interview_first: bool = False
    practice: list[PracticeItem] = Field(default_factory=list)


class StageView(BaseModel):
    stage_id: str
    title: str
    roadmap: RoadmapView                           # this stage's modules, concepts and edges; `progress` is the whole roadmap's
    steps: list[PathStepView] | list[CuratedStep]      # generated steps (scored videos) or curated ones
    outside: list[OutsideLink]
    extras: dict[str, ConceptExtra] = Field(default_factory=dict)       # by concept slug
