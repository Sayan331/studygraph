"""Data models for pack."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

FORMAT = "studygraph-pack-v1"


def _text(limit: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=limit)]


class _Item(BaseModel):
    model_config = ConfigDict(extra="ignore")


class PackQuestion(_Item):
    question: _text(400)
    strong_answer_includes: list[_text(300)] = Field(min_length=1, max_length=5)


class PackPractice(_Item):
    type: Literal["quick_check", "exercise", "task", "project"]
    title: _text(120)
    instructions: _text(2000)
    minutes: int = Field(ge=5, le=600)
    expected_result: _text(1000) | None = None
    hint: _text(500) | None = None


class PackVideo(_Item):
    link: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    youtube_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{11}$")] | None = None
    title: _text(200)
    channel: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    start_s: int | None = Field(default=None, ge=0, le=86_400)
    end_s: int | None = Field(default=None, ge=0, le=86_400)
    covers: _text(300)


class PackPage(_Item):
    url: _text(500)
    title: _text(200)
    summary: _text(300)


class PackTopic(_Item):
    id: _text(80)
    note: _text(1500)
    why_it_matters: _text(600)
    questions: list[PackQuestion] = Field(min_length=2, max_length=3)
    practice: list[PackPractice] = Field(min_length=1, max_length=2)
    videos: list[PackVideo] = Field(max_length=2)
    page: PackPage



class PackTopicRef(BaseModel):
    id: str
    title: str
    done: bool = False
    video: bool = False


class PackPart(BaseModel):
    number: int
    topics: list[PackTopicRef]


class PackStage(BaseModel):
    stage: str
    title: str
    state: Literal["waiting", "planning", "ready", "paused", "failed"]
    topics: int = 0
    written: int = 0
    parts: list[PackPart] = Field(default_factory=list)


class PackView(BaseModel):
    stages: list[PackStage]
    topics_per_part: int
    max_upload_bytes: int


class PackPrompt(BaseModel):
    stage: str
    part: int
    parts: int
    prompt: str


class PackProblem(BaseModel):
    id: str
    title: str = ""
    messages: list[str]


class PackResult(BaseModel):
    added: list[PackTopicRef] = Field(default_factory=list)
    problems: list[PackProblem] = Field(default_factory=list)
    videos_left_out: list[PackProblem] = Field(default_factory=list)
    hints: list[PackProblem] = Field(default_factory=list)
    shared_videos: list[str] = Field(default_factory=list)
    general: list[str] = Field(default_factory=list)
    fix_message: str = ""
