from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.fallback import FallbackItem
from app.schemas.graph import Depth
from app.schemas.mapping import Segment
from app.schemas.progress import ProgressSummary

Role = Literal["primary", "follow_up"]
GONE_KIND = "unavailable_video"


class PathSegment(Segment):
    ref: str = ""
    role: Role = "primary"
    shared_with: list[str] = Field(default_factory=list)
    veto_reason: str = ""


class CuratedSegment(BaseModel):
    """A stretch a person chose (a curated roadmap or a subject core). It was not judged by a model, so it has no score."""
    youtube_id: str
    start_s: int
    end_s: int
    role: Role
    ref: str
    summary: str
    whole: bool = False


class VideoInfo(BaseModel):
    youtube_id: str
    title: str
    channel_title: str = ""
    duration_s: int | None = None


class PathStepView(BaseModel):
    position: int
    concept_id: UUID | None = None
    concept_slug: str
    concept_title: str
    module_id: UUID
    level: Depth
    est_minutes: int | None
    gap: bool
    built: bool = False
    done: bool = False
    why_next: str
    watch_minutes: float = 0.0
    study_minutes: int = 0
    time_is_estimate: bool = False
    time_label: str = ""
    time_note: str = ""
    segments: list[PathSegment | CuratedSegment]
    fallback: list[FallbackItem] = Field(default_factory=list)
    vetoed_segments: list[PathSegment] = Field(default_factory=list)
    videos: dict[str, VideoInfo] = Field(default_factory=dict)
    unavailable_videos: int = 0


class PathView(BaseModel):
    roadmap_id: UUID
    steps: list[PathStepView]
    progress: ProgressSummary = Field(default_factory=ProgressSummary)



class EducatorStep(BaseModel):
    slug: str
    why_next: str = Field(description="One sentence: why this concept comes at this point in the path")
    veto_ref: str = Field(default="", description="The ref of ONE segment of this concept to remove, or '' for none")
    veto_reason: str = Field(default="", description="Why the segment is removed; required when veto_ref is set")


class EducatorBatch(BaseModel):
    steps: list[EducatorStep]
