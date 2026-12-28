"""
pack.py - the shapes of the prompt pack: what a learner's own chat answers ("studygraph-pack-v1") and what the screens receive.

Why this file exists:
- The answer is pasted or uploaded by the learner, so it is untrusted. These classes say exactly which fields are read, how long each may be and how
  many items it may hold. Each topic is validated on its own (app/algorithms/pack.py), so one bad topic does not stop the good ones.

Things a beginner may find surprising:
- `extra="ignore"`: a field the chat added by itself is dropped, not stored and not an error.
- An empty `videos` list is allowed and means "no video found". A video that turns out not to exist is left out, and the topic still goes in.
- A video is named by its link (or, as before, by its 11-character id): neither is required here, a video without both is simply left out.
"""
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
    link: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""    # the video's YouTube address: the id is read from it
    youtube_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{11}$")] | None = None
    title: _text(200)                                       # only to check that it is the video that was meant; YouTube's title is kept
    channel: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""   # not needed: YouTube's is kept
    start_s: int | None = Field(default=None, ge=0, le=86_400)
    end_s: int | None = Field(default=None, ge=0, le=86_400)
    covers: _text(300)                                      # what this video teaches about the topic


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


# ---------------------------------------------------------------- what the screens receive

class PackTopicRef(BaseModel):
    id: str
    title: str
    done: bool = False                                      # it has notes already
    video: bool = False                                     # it has at least one video


class PackPart(BaseModel):
    number: int
    topics: list[PackTopicRef]


class PackStage(BaseModel):
    stage: str
    title: str
    state: Literal["waiting", "planning", "ready", "paused", "failed"]
    topics: int = 0
    written: int = 0
    parts: list[PackPart] = Field(default_factory=list)     # empty while the subject is not planned


class PackView(BaseModel):
    stages: list[PackStage]                                 # prepared subjects are not listed: they need no prompt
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
    problems: list[PackProblem] = Field(default_factory=list)      # topics that were NOT added, and why
    videos_left_out: list[PackProblem] = Field(default_factory=list)   # added, but without a video that did not pass the check
    hints: list[PackProblem] = Field(default_factory=list)         # added, but worth a look
    shared_videos: list[str] = Field(default_factory=list)         # one line for each whole video that several topics use
    general: list[str] = Field(default_factory=list)               # trouble with the answer as a whole
    fix_message: str = ""                                          # to paste back into the chat; "" = nothing to fix
