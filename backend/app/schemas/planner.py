"""Data models for planner."""
import re
from typing import Literal

from pydantic import BaseModel, Field, StrictInt, field_validator, model_validator

from app.schemas.graph import Concept, ConceptGraph, ConceptOutline, Depth, Module, ModuleDetails, OutlineConcept

Kind = Literal["concept", "practical", "numerical"]
AreaKind = Literal["subject", "starter", "cases"]

MAX_PLANNED_MODULES = 24
MAX_AREA_TOPICS = 40
MAX_HEADINGS = 150
MAX_PLANNED_CONCEPTS = 1200

FILLER_WORDS = frozenset("introduction overview basics basic fundamentals fundamental revision recap tips tip careers career exam preparation".split())
JOINING_WORDS = frozenset("a an and the of to for in on study interview technique techniques general final".split())


def is_only_filler(name: str) -> bool:
    words = re.findall(r"[^\W_]+", name.lower())
    return any(w in FILLER_WORDS for w in words) and all(w in FILLER_WORDS | JOINING_WORDS for w in words)



class CourseHeading(BaseModel):
    """One standard part of the whole subject. The number is how areas and the final editor refer to it."""
    n: int
    heading: str = Field(min_length=2, max_length=160)


class Area(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    line: str = Field(min_length=10, max_length=300)
    kind: AreaKind
    covers: list[int]


class AreaList(BaseModel):
    """The standard parts of the subject first, then the areas they are put into."""
    usual_background: str = Field(max_length=600)
    course: list[CourseHeading] = Field(min_length=3, max_length=MAX_HEADINGS)
    areas: list[Area] = Field(min_length=3, max_length=14)

    @field_validator("areas")
    @classmethod
    def no_area_of_filler(cls, areas: list[Area]) -> list[Area]:
        bad = [a.name for a in areas if is_only_filler(a.name)]
        if bad:
            raise ValueError(f"these areas are not allowed (no introductions, revision, tips, careers or exam technique): {bad}")
        if not any(a.kind == "subject" for a in areas):
            raise ValueError('at least one area must have kind "subject"')
        return areas


class CourseTopic(BaseModel):
    """One topic of the independent course list, which is written without seeing the plan."""
    name: str = Field(min_length=2, max_length=80)
    line: str = Field(min_length=10, max_length=220)
    level: Depth
    type: Kind


class Topic(CourseTopic):
    needs: list[str] = Field(default_factory=list, max_length=4)


class TopicList(BaseModel):
    """The topics of one area. The model first lists what a full course covers and what interviewers ask: without that it writes little more
    than what the area's one-line description names."""
    course: list[str] = Field(min_length=1, max_length=MAX_AREA_TOPICS)
    asked: list[str] = Field(max_length=MAX_AREA_TOPICS)
    topics: list[Topic] = Field(min_length=3, max_length=MAX_AREA_TOPICS)


class CourseList(BaseModel):
    topics: list[CourseTopic] = Field(min_length=1, max_length=MAX_AREA_TOPICS)


class StarterTopicList(TopicList):
    """The topics of a starter area: a few refreshers are a complete answer, and there is nothing interviewers ask about them."""
    asked: list[str] = Field(default_factory=list, max_length=MAX_AREA_TOPICS)
    topics: list[Topic] = Field(min_length=1, max_length=MAX_AREA_TOPICS)



class Covered(BaseModel):
    n: int
    topics: list[str]


class Repeat(BaseModel):
    both: str
    keep: str
    drop: str
    line: str


class OffSubject(BaseModel):
    why: str
    id: str


class MissingTopic(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    line: str = Field(min_length=10, max_length=500)
    level: Depth
    type: Kind
    area: str
    after: str
    needs: list[str]


class WrongNeed(BaseModel):
    topic: str
    need: str


class Editor(BaseModel):
    covered: list[Covered] = Field(min_length=1, max_length=MAX_HEADINGS)
    repeats: list[Repeat]
    off_subject: list[OffSubject]
    missing: list[MissingTopic]
    wrong_needs: list[WrongNeed]


class SameLesson(BaseModel):
    n: StrictInt
    keep: str                   # the id of the topic that stays, or "" if the two are not the same lesson
    add: str                    # what the removed one teaches that the kept sentence does not say


class SameLessons(BaseModel):
    pairs: list[SameLesson] = Field(max_length=2 * MAX_PLANNED_CONCEPTS)


class GroupPick(BaseModel):
    group: str
    most: list[str] = Field(min_length=2, max_length=2)
    least: list[str] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def four_different(self) -> "GroupPick":
        if len({*self.most, *self.least}) != 4:
            raise ValueError("most and least must name 4 different topics")
        return self


class PriorityPicks(BaseModel):
    groups: list[GroupPick]


class Need(BaseModel):
    id: str
    quick: bool
    needed_by: list[str]


class Needs(BaseModel):
    topics: list[Need] = Field(max_length=MAX_PLANNED_CONCEPTS)


def picks_for(groups: dict[str, list[str]]) -> type[PriorityPicks]:
    class ExactPicks(PriorityPicks):
        @model_validator(mode="after")
        def every_group_once(self):
            got = [g.group for g in self.groups]
            if sorted(got) != sorted(groups):
                raise ValueError(f"answer every group exactly once; missing {sorted(set(groups) - set(got))}")
            wrong = [g.group for g in self.groups if not set(g.most + g.least) <= set(groups[g.group])]
            if wrong:
                raise ValueError(f"these groups name ids that are not in the group: {wrong}")
            return self
    return ExactPicks


def details_for(slugs: list[str]) -> type[ModuleDetails]:
    class ExactDetails(ModuleDetails):
        @model_validator(mode="after")
        def every_slug(self):
            missing = [s for s in slugs if s not in {d.slug for d in self.concepts}]
            if missing:
                raise ValueError(f"no entry for {missing}; return one for each listed concept, with its slug copied exactly")
            return self
    return ExactDetails



class PlanTopic(BaseModel):
    id: str
    name: str
    line: str
    level: Depth
    type: Kind
    needs: list[str] = Field(default_factory=list)
    from_second: bool = False
    from_editor: bool = False
    must_know: bool = False
    needed_first: bool = False
    score: int = 0
    rank: int | None = None


class PlanArea(BaseModel):
    id: str
    name: str
    line: str
    kind: AreaKind = "subject"
    covers: list[int] = Field(default_factory=list)
    topics: list[PlanTopic] = Field(default_factory=list)



class PlannedOutline(ConceptOutline):
    modules: list[Module] = Field(min_length=1, max_length=MAX_PLANNED_MODULES)
    concepts: list[OutlineConcept] = Field(min_length=1, max_length=MAX_PLANNED_CONCEPTS)


class PlannedGraph(ConceptGraph):
    modules: list[Module] = Field(min_length=1, max_length=MAX_PLANNED_MODULES)
    concepts: list[Concept] = Field(min_length=1, max_length=MAX_PLANNED_CONCEPTS)
