"""
cores.py - the shape of a subject core file (format "studygraph-core-v1") and of a published core.

Why this file exists:
- A core is one common subject, planned once, checked by a person and stored; new roadmaps copy it. This says exactly which fields a core file may
  have, so a wrong or broken file is refused instead of being copied into people's roadmaps.
- A concept and its videos, articles, note, questions and practice have the same shape as in a curated roadmap file (schemas/curated.py), so both
  are read by the same code.

Things a beginner may find surprising:
- `extra="forbid"` rejects a field that is not listed, and `strict=True` means "20" in quotes is not the number 20.
- What a field may hold is checked here; whether the file makes sense as a whole (ids, links, must-know share) is checked in algorithms/core_check.py.
"""
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.curated import ArticleResource, ConceptItem, PracticeItem, Slug, VideoResource, _Item, _text

FORMAT = "studygraph-core-v1"
MAX_CONCEPTS = 200
SUBJECT_MAX = 30                        # the subject's short id is put in front of every module and topic id of a copy


class CoreConcept(ConceptItem):
    priority: Literal["must", "good", "optional"]
    resources: list[Annotated[VideoResource | ArticleResource, Field(discriminator="type")]] = Field(default_factory=list)
    practice: list[PracticeItem] = Field(default_factory=list)
    helps_first: list[_text(120)] = Field(default_factory=list, max_length=10)   # titles of topics of other subjects that help to know first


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
    record: _text(300)                                   # the honest sentence: who wrote it and when
    made_on: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    planner: Literal["", "old", "new"] = ""
    models: list[_text(100)] = Field(default_factory=list, max_length=10)


class TopicPair(_Item):
    """One topic of this core and one of another subject's core."""
    subject: Slug
    topic: Slug                                          # in this core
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
    same_as: list[TopicPair] = Field(default_factory=list)          # both cores teach it: a roadmap with both keeps the earlier stage's
    kept_apart: list[TopicPair] = Field(default_factory=list)       # they look alike but are two topics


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
    from_curated: str = ""                                   # a curated roadmap file in the private folder
    plan_topic: _text(100) | None = None                     # or: plan this subject from a blank form (asks the model)
    planner: Literal["old", "new"] = "old"
    subject: Annotated[Slug, StringConstraints(max_length=SUBJECT_MAX)]
    title: _text(100)
    accepted_names: list[_text(100)] = Field(min_length=1, max_length=30)
    covers: _text(400)
    not_covered: _text(400)
    stability: Literal["stable", "fast"]
    record: _text(300)
    outcome: _text(400) | None = None                        # None = the stage's outcome in the file, or a written one for a planned core
    modules: list[Slug] = Field(default_factory=list)        # from_curated: which modules of the file
    priority: dict[str, Literal["must", "good", "optional"]] = Field(default_factory=dict)        # topic id -> new priority
    rewrite: dict[str, dict[str, str]] = Field(default_factory=dict)     # topic id -> {field: new text}
    reasons: dict[str, str] = Field(default_factory=dict)    # topic id -> why it was changed (for the list of changes)
    same_as: list[TopicPair] = Field(default_factory=list)
    kept_apart: list[TopicPair] = Field(default_factory=list)
