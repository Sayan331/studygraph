"""
curated.py - the shape of a hand-written roadmap file (format "curated-roadmap-v1").

Why this file exists:
- A curated roadmap is written outside the app as one JSON file. These models say exactly which fields it may have and how long each may be, so a
  typing mistake is reported instead of silently ignored.
- Each concept, resource and practice item is validated on its own (see app/algorithms/curated_check.py). That is why `concepts`, `resources` and
  `practice` are plain lists here: one bad item must not stop the other checks.

Things a beginner may find surprising:
- `strict=True` means no silent conversions: "20" in quotes is not the number 20.
- `extra="forbid"` rejects a field that is not listed here.
"""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.graph import SLUG_PATTERN, Depth

FORMAT = "curated-roadmap-v1"
MAX_MODULES = 200
MAX_CONCEPTS = 800


def _text(limit: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=limit)]


Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN, max_length=80)]


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class VideoResource(_Item):
    type: Literal["video"]
    youtube_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{11}$")]
    title: _text(200)
    channel: _text(100)
    role: Literal["primary", "follow_up"]
    start_s: int | None = Field(default=None, ge=0)
    end_s: int | None = Field(default=None, ge=0)
    summary: _text(300)
    depth: Literal["intro", "working", "interview"] = "working"
    timestamps_checked: bool = False


class ArticleResource(_Item):
    type: Literal["article"]
    url: _text(500)
    title: _text(200)
    section: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    summary: _text(300)


class PracticeItem(_Item):
    type: Literal["quick_check", "exercise", "task", "project"]
    title: _text(120)
    instructions: _text(2000)
    minutes: int = Field(ge=1, le=6000)
    url: _text(500) | None = None
    expected_result: _text(1000) | None = None
    hint: _text(500) | None = None


class Question(_Item):
    question: _text(400)
    follow_ups: list[_text(400)] = Field(default_factory=list, max_length=3)
    strong_answer_includes: list[_text(300)] = Field(default_factory=list, max_length=5)


class Related(_Item):
    concept: Slug
    kind: Literal["uses", "part_of", "alternative_to"]


class ConceptItem(_Item):
    id: Slug
    module: Slug
    title: _text(120)
    level: Depth
    description: _text(1000)
    why_it_matters: _text(600)
    relates_to: _text(600)
    est_minutes: int | None = Field(default=None, ge=5, le=600)
    weight: float = Field(default=0.5, ge=0, le=1)
    priority: Literal["must", "good", "optional"] | None = None
    interview_first: bool = False
    rank: int | None = Field(default=None, ge=1)             # lower is better; breaks ties only, prerequisites always win
    key_terms: list[_text(80)] = Field(default_factory=list, max_length=10)
    questions: list[Question] = Field(default_factory=list, max_length=4)
    prerequisites: list[Slug] = Field(default_factory=list)
    related: list[Related] = Field(default_factory=list)
    why_next: _text(300) | None = None
    note: _text(1000) | None = None
    resources: list[Any]
    practice: list[Any] = Field(default_factory=list)


class Source(_Item):
    """A page the author built the roadmap from (a syllabus, a guide)."""
    title: _text(200)
    url: _text(500)


class StageItem(_Item):
    id: Slug
    title: _text(120)
    outcome: _text(400)
    project: Any = None
    author_hours: float | None = Field(default=None, gt=0)    # the author's own estimate, including reading and revision


class ModuleItem(_Item):
    id: Annotated[str, StringConstraints(pattern=SLUG_PATTERN, max_length=60)]
    title: _text(120)
    stage: Slug


class RoadmapHeader(_Item):
    format: Literal["curated-roadmap-v1"]
    partial: bool = False                                     # true = the file holds only some stages of the roadmap
    title: _text(200)
    topics: list[_text(100)] = Field(min_length=1, max_length=5)
    label: _text(100) | None = None
    author_hours: float | None = Field(default=None, gt=0)
    sources: list[Any] = Field(default_factory=list)
    sources_note: _text(500) | None = None
    stages: list[Any] = Field(min_length=1)
    modules: list[Any] = Field(min_length=1)
    concepts: list[Any] = Field(min_length=1)
