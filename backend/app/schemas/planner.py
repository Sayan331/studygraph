"""
planner.py - data shapes of the area-by-area planner: what each model call must answer, and the plan the code builds from the answers.

Why this file exists:
- Every step of the planner asks the model for one small JSON object. These classes are what the prompts in config/prompts/planner_*.md are
  written for, so the field names here and there must agree.
- The plan itself (areas and their topics) is a model too, so it can be saved as JSON after each step and loaded again by a retry.
- A broad subject has far more topics than the single-reply planner allows, so the two subclasses at the end raise the size limits. The
  original classes are left as they are: their JSON schema is sent to the model, and the old planner must not change.

Field order matters in the answer classes: a light model writes the fields in this order, so a field that makes it think comes before the one that decides.
"""
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.graph import Concept, ConceptGraph, ConceptOutline, Depth, Module, ModuleDetails, OutlineConcept

Kind = Literal["concept", "practical", "numerical"]
AreaKind = Literal["subject", "starter", "cases"]     # starter = prepares for the subject; cases = the closing area of whole cases

MAX_PLANNED_MODULES = 24
MAX_AREA_TOPICS = 40            # per list: an area is written twice (its own topics, then an independent course list)
MAX_HEADINGS = 150              # numbered standard parts of a whole subject
MAX_PLANNED_CONCEPTS = 1200     # more than 14 areas of two full lists can produce, so a finished plan is never refused

# An area whose name holds nothing but these words teaches nothing ("Introduction", "Final Revision", "Exam Tips").
FILLER_WORDS = frozenset("introduction overview basics basic fundamentals fundamental revision recap tips tip careers career exam preparation".split())
JOINING_WORDS = frozenset("a an and the of to for in on study interview technique techniques general final".split())


def is_only_filler(name: str) -> bool:
    """True when every word of the name is filler or a joining word, and at least one is filler. "Memory Basics" is not: it names something."""
    words = re.findall(r"[^\W_]+", name.lower())
    return any(w in FILLER_WORDS for w in words) and all(w in FILLER_WORDS | JOINING_WORDS for w in words)


# ---------- What each step answers ----------

class CourseHeading(BaseModel):
    """One standard part of the whole subject. The number is how areas and the final editor refer to it."""
    n: int
    heading: str = Field(min_length=2, max_length=160)


class Area(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    line: str = Field(min_length=10, max_length=300)
    kind: AreaKind
    covers: list[int]                         # numbers of the course parts taught here; empty for a starter area


class AreaList(BaseModel):
    """The standard parts of the subject first, then the areas they are put into."""
    usual_background: str = Field(max_length=600)
    course: list[CourseHeading] = Field(min_length=3, max_length=MAX_HEADINGS)
    areas: list[Area] = Field(min_length=3, max_length=14)

    @field_validator("areas")
    @classmethod
    def no_area_of_filler(cls, areas: list[Area]) -> list[Area]:
        """Only a name that is nothing but filler is sent back: a stricter rule made the model rewrite the list and lose real content."""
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


# The final editor's answer: a list of changes, not a rewritten plan. Its strings are not capped tightly, because a refused answer costs a
# scarce strong-model request. No list has a default, so an empty object is a broken answer and not "nothing to change".

class Covered(BaseModel):
    n: int
    topics: list[str]                         # ids of the topics that teach this standard part; empty = nobody does


class Repeat(BaseModel):
    both: str
    keep: str
    drop: str
    line: str                                 # a new sentence for the kept topic, or empty


class OffSubject(BaseModel):
    why: str
    id: str


class MissingTopic(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    line: str = Field(min_length=10, max_length=500)
    level: Depth
    type: Kind
    area: str
    after: str                                # id of the topic it is taught behind, or empty for the start of the area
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
    """PriorityPicks that must answer every group, each with ids from that group."""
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
    """ModuleDetails that must cover every concept asked about, so a skipped one is asked for again."""
    class ExactDetails(ModuleDetails):
        @model_validator(mode="after")
        def every_slug(self):
            missing = [s for s in slugs if s not in {d.slug for d in self.concepts}]
            if missing:
                raise ValueError(f"no entry for {missing}; return one for each listed concept, with its slug copied exactly")
            return self
    return ExactDetails


# ---------- The plan the code builds (saved as JSON between steps) ----------

class PlanTopic(BaseModel):
    id: str                                   # t001, t002, ... : what the later prompts call the topic
    name: str
    line: str
    level: Depth
    type: Kind
    needs: list[str] = Field(default_factory=list)      # ids of EARLIER topics, so there can be no loop
    from_second: bool = False                 # added from the independent course list
    from_editor: bool = False                 # added by the final editor as a standard topic nobody had written
    must_know: bool = False                   # ranked in the top share of the subject
    needed_first: bool = False                # ranked lower, but a must-know topic needs it
    score: int = 0                            # times picked as "most" minus times picked as "least"
    rank: int | None = None                   # 1 = most important in the whole subject


class PlanArea(BaseModel):
    id: str                                   # a1, a2, ...
    name: str
    line: str
    kind: AreaKind = "subject"
    covers: list[int] = Field(default_factory=list)     # numbers of the standard parts this area must teach
    topics: list[PlanTopic] = Field(default_factory=list)


# ---------- A larger graph ----------

class PlannedOutline(ConceptOutline):
    modules: list[Module] = Field(min_length=1, max_length=MAX_PLANNED_MODULES)
    concepts: list[OutlineConcept] = Field(min_length=1, max_length=MAX_PLANNED_CONCEPTS)


class PlannedGraph(ConceptGraph):
    modules: list[Module] = Field(min_length=1, max_length=MAX_PLANNED_MODULES)
    concepts: list[Concept] = Field(min_length=1, max_length=MAX_PLANNED_CONCEPTS)
