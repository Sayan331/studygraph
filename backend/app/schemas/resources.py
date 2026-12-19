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


class Chapter(BaseModel):
    title: str
    start_s: float = Field(ge=0)


class ChannelInfo(BaseModel):
    channel_id: str
    handle: str | None = None
    title: str
    uploads_playlist_id: str | None = None


class VideoMeta(BaseModel):
    """What the YouTube Data API tells us about one video (no transcript)."""

    youtube_id: str
    title: str
    description: str = ""
    channel_id: str
    channel_title: str = ""
    duration_s: int = Field(ge=0)
    published_at: str | None = None
    has_captions: bool = False          # contentDetails.caption: captions exist, so a transcript fetch can work
    chapters: list[Chapter] = Field(default_factory=list)

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.youtube_id}"
