"""
path.py - data shapes for the ordered study path: what a path step holds, what the educator returns, what GET /roadmaps/{id}/path returns.

Why this file exists:
- `PathSegment` extends the `Segment` with what choosing across a module adds: a `ref` (stable name of the stretch), a `role`
  (primary or follow-up), `shared_with` (other concepts the same stretch also covers: watch it once) and, for vetoed segments, the
  educator's reason. Every added field has a default, so segments saved before still load.
- It never holds transcript text: only the judge's own one-sentence summary.
- `EducatorBatch` is the strict shape the educator LLM must answer in; code validates it before anything is saved.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.fallback import FallbackItem
from app.schemas.graph import Depth
from app.schemas.mapping import Segment
from app.schemas.progress import ProgressSummary

Role = Literal["primary", "follow_up"]


class PathSegment(Segment):
    ref: str = ""                                   # "<youtube_id>:<start>-<end>" of the stretch shown to the learner
    role: Role = "primary"
    shared_with: list[str] = Field(default_factory=list)    # slugs of other concepts this same stretch covers
    veto_reason: str = ""                           # set only on vetoed segments


class CuratedSegment(BaseModel):
    """A stretch a person chose (a curated roadmap or a subject core). It was not judged by a model, so it has no score."""
    youtube_id: str
    start_s: int
    end_s: int
    role: Role
    ref: str
    summary: str
    whole: bool = False            # True = the whole video, so no start and end are shown


class VideoInfo(BaseModel):
    youtube_id: str
    title: str
    channel_title: str = ""
    duration_s: int | None = None


class PathStepView(BaseModel):
    position: int
    concept_id: UUID | None = None                  # for POST /nodes/{id}/regenerate and the review loop
    concept_slug: str
    concept_title: str
    module_id: UUID
    level: Depth
    est_minutes: int | None
    gap: bool
    built: bool = False                             # False = the path builder has not run for this step yet
    done: bool = False                              # this learner marked the concept done
    why_next: str
    watch_minutes: float = 0.0                      # total length of the segments shown (primary + follow-ups), computed in code
    study_minutes: int = 0                          # worked out by algorithms/timing.py, never the planner's guess (`est_minutes`)
    time_is_estimate: bool = False                  # True = not prepared yet: a planning allowance
    time_label: str = ""                            # e.g. "16 min" or "about 42 min (estimate)"
    time_note: str = ""                             # what the number is made of, one sentence
    segments: list[PathSegment | CuratedSegment]    # shown to the learner, primary first
    fallback: list[FallbackItem] = Field(default_factory=list)   # article links / a labelled note, only for steps with no video
    vetoed_segments: list[PathSegment] = Field(default_factory=list)   # removed by the educator, with the reason
    videos: dict[str, VideoInfo] = Field(default_factory=dict)         # title/channel for the videos used above


class PathView(BaseModel):
    roadmap_id: UUID
    steps: list[PathStepView]
    progress: ProgressSummary = Field(default_factory=ProgressSummary)   # whole roadmap, even when `module_id` filters the steps


# ---- the educator's answer (validated, then reconciled by code)

class EducatorStep(BaseModel):
    slug: str
    why_next: str = Field(description="One sentence: why this concept comes at this point in the path")
    veto_ref: str = Field(default="", description="The ref of ONE segment of this concept to remove, or '' for none")
    veto_reason: str = Field(default="", description="Why the segment is removed; required when veto_ref is set")


class EducatorBatch(BaseModel):
    steps: list[EducatorStep]
