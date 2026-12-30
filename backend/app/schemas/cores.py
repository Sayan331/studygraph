"""Data models for cores."""
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.curated import ArticleResource, ConceptItem, PracticeItem, Slug, VideoResource, _Item, _text

FORMAT = "studygraph-core-v1"
MAX_CONCEPTS = 200
SUBJECT_MAX = 30


class CoreConcept(ConceptItem):
    priority: Literal["must", "good", "optional"]
    resources: list[Annotated[VideoResource | ArticleResource, Field(discriminator="type")]] = Field(default_factory=list)
    practice: list[PracticeItem] = Field(default_factory=list)
    helps_first: list[_text(120)] = Field(default_factory=list, max_length=10)


class CoreModule(_Item):
    id: Slug
    title: _text(120)


class CoreVideo(_Item):
    """What YouTube said about a video when the core was made (to be refreshed every month: YouTube allows 30 days)."""
    title: _text(300)
    channel: _text(200)
    duration_s: int = Field(ge=1)


class CoreOrigin(_Item):
    """Where the core came from. There are two ways only: cut from a curated file, or planned from a blank form."""
    kind: Literal["curated_file", "blank_form"]
    record: _text(300)
    made_on: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    planner: Literal["", "old", "new"] = ""
    models: list[_text(100)] = Field(default_factory=list, max_length=10)


class TopicPair(_Item):
    """One topic of this core and one of another subject's core."""
    subject: Slug
    topic: Slug
    their_topic: Slug


class CoreFile(_Item):
    format: Literal["studygraph-core-v1"]
    subject: Annotated[Slug, StringConstraints(max_length=SUBJECT_MAX)]
    title: _text(100)
    accepted_names: list[_text(100)] = Field(min_length=1, max_length=30)
    covers: _text(400)
    not_covered: _text(400)
    stability: Literal["stable", "fast"]
    origin: CoreOrigin
    outcome: _text(400)
    project: PracticeItem | None = None
    modules: list[CoreModule] = Field(min_length=1, max_length=40)
    concepts: list[CoreConcept] = Field(min_length=1, max_length=MAX_CONCEPTS)
    videos: dict[str, CoreVideo] = Field(default_factory=dict)
    same_as: list[TopicPair] = Field(default_factory=list)
    kept_apart: list[TopicPair] = Field(default_factory=list)


class PublishedCore(BaseModel):
    """One stored version (field_maps.map)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["core"] = "core"
    subject: str
    version: int = Field(ge=1)
    state: Literal["published", "withdrawn"] = "published"
    published_on: date
    check_again: date
    core: CoreFile


class Recipe(_Item):
    """What `subject_core make` reads: where the core comes from and every change to make on the way. Exactly one of the two sources."""
    from_curated: str = ""
    plan_topic: _text(100) | None = None
    planner: Literal["old", "new"] = "old"
    subject: Annotated[Slug, StringConstraints(max_length=SUBJECT_MAX)]
    title: _text(100)
    accepted_names: list[_text(100)] = Field(min_length=1, max_length=30)
    covers: _text(400)
    not_covered: _text(400)
    stability: Literal["stable", "fast"]
    record: _text(300)
    outcome: _text(400) | None = None
    modules: list[Slug] = Field(default_factory=list)
    priority: dict[str, Literal["must", "good", "optional"]] = Field(default_factory=dict)
    rewrite: dict[str, dict[str, str]] = Field(default_factory=dict)
    reasons: dict[str, str] = Field(default_factory=dict)
    same_as: list[TopicPair] = Field(default_factory=list)
    kept_apart: list[TopicPair] = Field(default_factory=list)
