"""
resources.py - data shapes for videos, transcripts and chunks.

Why this file exists:
- Every transcript provider answers in its own format (Supadata: offsets in milliseconds). We convert once, at
  the edge, into `TranscriptSegment` (seconds, start and end), and everything after that speaks seconds.
- `Chunk` is the unit we store, embed and search: a ~60-90 s stretch of transcript with its start and end time.
- Transcript text is server-side only: none of these types is ever returned by an API endpoint.
"""
from pydantic import BaseModel, Field, model_validator


class TranscriptSegment(BaseModel):
    """One caption line as the provider gave it, converted to seconds."""

    text: str
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)

    @model_validator(mode="after")
    def ends_after_it_starts(self) -> "TranscriptSegment":
        if self.end_s < self.start_s:
            raise ValueError("a segment cannot end before it starts")
        return self


class Chunk(BaseModel):
    """A stretch of transcript to embed and search; `text` is the joined caption lines."""

    start_s: float
    end_s: float
    text: str
