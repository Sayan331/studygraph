"""Data models for subjects."""
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator

from app.algorithms import promises

from app.schemas.graph import InterviewQuestion
from app.schemas.profile import Goal, Level

ReasonFrom = Literal["asked", "added", "in_words", "role", "background", "job_description", "project", "usual"]
Scope = Literal["complete", "some"]
Writer = Literal["studygraph", "chat"]
_Name = Annotated[str, StringConstraints(max_length=200)]


class PlanForm(BaseModel):
    """Everything the first screen asks. All of it is optional; a form with nothing to go on is refused before any model call."""

    model_config = ConfigDict(extra="forbid")

    goal: Goal = "placement"
    in_words: str = Field(default="", max_length=600)
    target_role: str = Field(default="", max_length=100)
    background: str = Field(default="", max_length=1000)
    wanted: list[_Name] = Field(default_factory=list, max_length=12)
    known_topics: list[_Name] = Field(default_factory=list, max_length=30)
    job_description: str = Field(default="", max_length=6000)
    project_ids: list[UUID] = Field(default_factory=list, max_length=5)
    weekly_hours: int = Field(default=10, ge=1, le=80)
    deadline: date | None = None


class FindSubjects(BaseModel):
    form: PlanForm


class CoreOption(BaseModel):
    """A prepared subject that a name matches, or might."""

    subject: str
    title: str
    version: int
    published_on: date
    covers: str
    not_covered: str


class CoreChoice(BaseModel):
    kind: Literal["matched", "unsure", "none"] = "none"
    options: list[CoreOption] = Field(default_factory=list)


class Suggestion(BaseModel):
    name: str
    reason_from: ReasonFrom
    quote: str = ""
    project: str = ""
    usual_for: str = ""
    level: Level | None = None
    core: CoreChoice = Field(default_factory=CoreChoice)


class Calls(BaseModel):
    light: int
    strong: int


class SubjectCalls(BaseModel):
    """About how many model calls building ONE subject takes (estimates from config/limits.yaml)."""

    planned: Calls
    prepared: Calls


class LeftOut(BaseModel):
    no_reason: int = 0
    over_limit: int = 0
    instructions: int = 0


class FoundSubjects(BaseModel):
    subjects: list[Suggestion]
    calls: SubjectCalls
    personal: bool
    left_out: LeftOut = Field(default_factory=LeftOut)
    contacts_removed: bool = False
    model_calls: int = 0
    nothing_found: bool = False


class MatchSubject(BaseModel):
    """"Add a subject": one name, and the names already on the screen."""

    name: _Name
    existing: list[_Name] = Field(default_factory=list, max_length=30)


class MatchedSubject(BaseModel):
    duplicate_of: str | None = None
    subject: Suggestion | None = None


class ChosenSubject(BaseModel):
    name: _Name
    reason_from: ReasonFrom = "added"
    quote: str = Field(default="", max_length=300)
    project: str = Field(default="", max_length=200)
    usual_for: str = Field(default="", max_length=100)
    level: Level | None = None
    ticked: bool = False
    use_core: str | None = Field(default=None, max_length=60)


class BuildSubjects(BaseModel):
    form: PlanForm
    scope: Scope
    subjects: list[ChosenSubject] = Field(min_length=1, max_length=20)
    writer: Writer = "studygraph"


class SubjectBuilt(BaseModel):
    roadmap_id: UUID
    job_id: UUID | None = None
    stages: int = 1


class ContinueBuild(BaseModel):
    light: bool = False



class Prepared(BaseModel):
    subject: str
    title: str
    version: int
    published_on: date


class PersonalState(BaseModel):
    state: Literal["none", "pending", "done", "failed"] = "none"
    raised: int = 0
    added: int = 0
    job_id: UUID | None = None
    error: str | None = None


class TopicNote(BaseModel):
    kind: Literal["raised", "extra", "known", "overlap"]
    reason_from: ReasonFrom | Literal["known", "overlap"] = "known"
    quote: str = ""
    project: str = ""


class SharedTopic(BaseModel):
    """A topic left out of a later subject because an earlier one teaches it."""
    title: str
    with_title: str
    stage: str


class PlanSubject(BaseModel):
    name: str
    reason_from: ReasonFrom
    quote: str = ""
    project: str = ""
    usual_for: str = ""
    level: Level | None = None
    state: Literal["waiting", "planning", "ready", "paused", "failed", "not_chosen"]
    stage: str = ""
    title: str = ""
    error: str = ""
    basic: bool = False
    prepared: Prepared | None = None
    personal: PersonalState = Field(default_factory=PersonalState)
    topics: int = 0
    written: int = 0
    shared: list[SharedTopic] = Field(default_factory=list)


class BuildJob(BaseModel):
    id: UUID
    status: str


class Plan(BaseModel):
    scope: Scope
    writer: Writer = "studygraph"
    subjects: list[PlanSubject]
    personal: PersonalState = Field(default_factory=PersonalState)
    module_id: UUID | None = None
    notes: dict[str, list[TopicNote]] = Field(default_factory=dict)
    prepared_concepts: list[str] = Field(default_factory=list)
    job: BuildJob | None = None
    writing: dict[str, UUID] = Field(default_factory=dict)
    can_continue: bool = False
    pause: str = ""
    hours_planned: int = 0
    hours_available: int | None = None


class PlanAnswer(BaseModel):
    plan: Plan | None = None



class FoundSubject(BaseModel):
    name: str = ""
    quote: str = Field(default="", description="Words copied exactly from the input that show why this subject is needed")
    usual_for: str = Field(default="", description="Only without a quote: the words of the input that name the role this subject is usual for")
    level: str = Field(default="", description="none, beginner, intermediate or advanced; only if the input says so")
    level_quote: str = Field(default="", description="The exact words of the input that say the level")


class SubjectsAnswer(BaseModel):
    subjects: list[FoundSubject] = Field(default_factory=list, max_length=60)


class RaisedTopic(BaseModel):
    topic: str = Field(default="", description="The id of a topic of the list")
    quote: str = ""


class ExtraTopic(BaseModel):
    title: str = ""
    quote: str = ""
    level: str = Field(default="core", description="foundation, core or advanced")
    needs: list[str] = Field(default_factory=list, description="Ids of topics of the list to learn first")


class PersonalAnswer(BaseModel):
    raised: list[RaisedTopic] = Field(default_factory=list, max_length=80)
    added: list[ExtraTopic] = Field(default_factory=list, max_length=40)


class ExtraNote(BaseModel):
    title: str = ""
    description: str = ""
    why_it_matters: str = ""
    relates_to: str = ""
    questions: list[InterviewQuestion] = Field(default_factory=list)

    @model_validator(mode="after")
    def no_promised_defences(self) -> "ExtraNote":
        topic = f"{self.title} {self.description}"
        self.description = promises.honest(self.description, topic)
        self.why_it_matters = promises.honest(self.why_it_matters, topic)
        self.relates_to = promises.honest(self.relates_to, topic)
        promises.honest_questions(self.questions, topic)
        return self


class ExtraNotesAnswer(BaseModel):
    topics: list[ExtraNote] = Field(default_factory=list, max_length=40)


class SameTopic(BaseModel):
    n: StrictInt
    same: StrictInt


class SharedAnswer(BaseModel):
    pairs: list[SameTopic] = Field(default_factory=list, max_length=200)


class MissingTopic(BaseModel):
    n: StrictInt
    closest: StrictInt
    missing: list[str]


class MissingAnswer(BaseModel):
    items: list[MissingTopic]
