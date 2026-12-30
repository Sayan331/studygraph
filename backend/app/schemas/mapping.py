"""Data models for mapping."""
from typing import Literal

from pydantic import BaseModel, Field

JudgedDepth = Literal["intro", "working", "interview"]


class ChunkVerdict(BaseModel):
    ref: str = Field(description="The excerpt's ref, c1, c2, ...")
    coverage: int = Field(ge=0, le=3)
    depth: JudgedDepth
    clarity: int = Field(ge=1, le=3)
    summary: str = Field(default="", max_length=300, description="One sentence in the judge's own words; '' when coverage is 0")


class VerdictBatch(BaseModel):
    verdicts: list[ChunkVerdict]


class ConceptRating(BaseModel):
    concept: str = Field(description="The concept's ref: k1, k2, ...")
    rating: int = Field(ge=0, le=3, description="How likely the video teaches it, from its title and chapter titles")


class VideoRating(BaseModel):
    ref: str = Field(description="The video's ref: v1, v2, ...")
    teaches: list[ConceptRating] = Field(default_factory=list)


class RatingBatch(BaseModel):
    videos: list[VideoRating]


class Segment(BaseModel):
    """One recommended stretch of one video for one concept. Never contains transcript text."""

    youtube_id: str
    start_s: float
    end_s: float
    score: float
    coverage: float
    depth: JudgedDepth
    clarity: float
    summary: str = ""
    preferred_channel: bool = False
    low_confidence: bool = False
