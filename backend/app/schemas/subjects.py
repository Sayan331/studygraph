"""
subjects.py - the shapes of the subject form: what the learner fills in, the subjects found, what is built, and what the model may answer.

Why this file exists:
- Step 1 turns a goal, a job description and projects into a list of subjects; step 2 builds one of them. These classes are what travels between
  the screen and the server, so both are checked.
- The model's answers (at the end) are deliberately lenient: every field has a default, so ONE bad entry does not spoil the whole answer.
  algorithms/subjects.py and algorithms/personal.py then check each entry and drop what cannot be proved.

Things a beginner may find surprising:
- A "reason" is never the model's own sentence. It is the learner's words (`quote`), found again by code, plus where they were found (`reason_from`).
- "usual" is the one other kind: the form names a job but not this subject. It carries the role (`usual_for`, also the learner's words) and never
  a quote, so the screen cannot show it as something they wrote about the subject.
"""
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.algorithms import promises

from app.schemas.graph import InterviewQuestion
from app.schemas.profile import Goal, Level

ReasonFrom = Literal["asked", "added", "in_words", "role", "background", "job_description", "project", "usual"]
Scope = Literal["complete", "some"]
Writer = Literal["studygraph", "chat"]     # who writes a planned subject's notes: StudyGraph with the learner's key, or their own chat
_Name = Annotated[str, StringConstraints(max_length=200)]


class PlanForm(BaseModel):
    """Everything the first screen asks. All of it is optional; a form with nothing to go on is refused before any model call."""

    model_config = ConfigDict(extra="forbid")

    goal: Goal = "placement"
    in_words: str = Field(default="", max_length=600)
    target_role: str = Field(default="", max_length=100)
    background: str = Field(default="", max_length=1000)
    wanted: list[_Name] = Field(default_factory=list, max_length=12)              # subjects the learner already wants
    known_topics: list[_Name] = Field(default_factory=list, max_length=30)
    job_description: str = Field(default="", max_length=6000)
    project_ids: list[UUID] = Field(default_factory=list, max_length=5)          # their own projects (Projects must be on)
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
    quote: str = ""                        # the learner's own words, or a line of their project
    project: str = ""                      # the project's name, when the reason is from a project
    usual_for: str = ""                    # the role named in the form, when the reason is "usual"
    level: Level | None = None
    core: CoreChoice = Field(default_factory=CoreChoice)


class Calls(BaseModel):
    light: int
    strong: int


class SubjectCalls(BaseModel):
    """About how many model calls building ONE subject takes (estimates from config/limits.yaml)."""

    planned: Calls
    prepared: Calls                        # a prepared subject, with whatever personal part this form needs (often none)


class LeftOut(BaseModel):
    no_reason: int = 0                     # suggested without words that could be found in the form
    over_limit: int = 0
    instructions: int = 0                  # lines that read like orders to an AI, removed before anything was sent


class FoundSubjects(BaseModel):
    subjects: list[Suggestion]
    calls: SubjectCalls
    personal: bool                         # true = the form says something a prepared subject can be fitted to
    left_out: LeftOut = Field(default_factory=LeftOut)
    contacts_removed: bool = False
    model_calls: int = 0
    nothing_found: bool = False            # the texts were read and gave no subject beyond those the learner named: they add by hand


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
    use_core: str | None = Field(default=None, max_length=60)     # the learner's answer to "use the prepared one?"; None = plan it


class BuildSubjects(BaseModel):
    form: PlanForm
    scope: Scope                           # "complete" = every subject listed; "some" = the ticked ones
    subjects: list[ChosenSubject] = Field(min_length=1, max_length=20)
    writer: Writer = "studygraph"


class SubjectBuilt(BaseModel):
    roadmap_id: UUID
    job_id: UUID | None = None             # None = nothing to run: every subject is prepared and ready now
    stages: int = 1                        # how many subjects the roadmap has


class ContinueBuild(BaseModel):
    light: bool = False                    # go on without the stronger model (its daily limit is used up)


# ---------------------------------------------------------------- what was built (GET /subjects/plans/{id})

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
    kind: Literal["raised", "extra", "known"]
    reason_from: ReasonFrom | Literal["known"] = "known"
    quote: str = ""
    project: str = ""


class SharedTopic(BaseModel):
    """A topic left out of a later subject because an earlier one teaches it."""
    title: str
    with_title: str
    stage: str                             # the earlier subject's title


class PlanSubject(BaseModel):
    name: str
    reason_from: ReasonFrom
    quote: str = ""
    project: str = ""
    usual_for: str = ""
    level: Level | None = None
    state: Literal["waiting", "planning", "ready", "paused", "failed", "not_chosen"]
    stage: str = ""                        # the stage's name in the roadmap; "" when it was not chosen
    title: str = ""
    error: str = ""
    basic: bool = False                    # planned by the light model
    prepared: Prepared | None = None
    personal: PersonalState = Field(default_factory=PersonalState)
    topics: int = 0
    written: int = 0                       # topics that have their notes
    shared: list[SharedTopic] = Field(default_factory=list)


class BuildJob(BaseModel):
    id: UUID
    status: str


class Plan(BaseModel):
    scope: Scope
    writer: Writer = "studygraph"
    subjects: list[PlanSubject]            # the stages in their order, then the subjects not chosen
    personal: PersonalState = Field(default_factory=PersonalState)        # all stages together
    module_id: UUID | None = None                          # the first module "For your job and projects"
    notes: dict[str, list[TopicNote]] = Field(default_factory=dict)       # concept id -> why it is there or moved up
    prepared_concepts: list[str] = Field(default_factory=list)            # concept ids copied from a prepared subject
    job: BuildJob | None = None            # the newest build
    writing: dict[str, UUID] = Field(default_factory=dict)                # stage -> the job writing its notes now
    can_continue: bool = False
    pause: str = ""                        # why the build paused: "daily", "strong", "quota", "provider", "auth", "stopped"
    hours_planned: int = 0
    hours_available: int | None = None     # until the learner's date; None without a date


class PlanAnswer(BaseModel):
    plan: Plan | None = None               # None = this roadmap was not built with the subject form


# ---------------------------------------------------------------- what the model answers (each entry is checked by code afterwards)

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


class SamePair(BaseModel):
    n: int                   # the pair's number in the request
    same: bool


class SharedAnswer(BaseModel):
    pairs: list[SamePair] = Field(default_factory=list, max_length=200)
