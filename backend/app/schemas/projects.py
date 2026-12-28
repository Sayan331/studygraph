"""
projects.py - the shapes of everything about a learner's project: what the model must answer, what we keep, and what the screens get.

Why this file exists:
- The model answers in a fixed shape, so code can check every part of it (does this file exist? are these words in it?).
- The shapes the model fills have no length limits on purpose: code cuts what is too long. A limit here would turn a long sentence into a
  second model call.
- A "finding" is one thing we can point at in the project's own text: a technology, a concept or a design decision, with the file, the lines
  and our own copy of the quoted words.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

ChainId = Literal["theory", "decisions", "alternatives", "breaks", "scale", "testing"]
FindingKind = Literal["technology", "concept", "decision"]
Label = Literal["repo_says", "seen_in_code", "no_reason"]


# ---------------------------------------------------------------- what the model answers

class SeenAnswer(BaseModel):
    name: str
    file: str
    quote: str


class DecisionAnswer(BaseModel):
    decision: str
    file: str
    quote: str
    reason_file: str = ""
    reason_quote: str = ""


class FindingsAnswer(BaseModel):
    technologies: list[SeenAnswer] = Field(default_factory=list)
    concepts: list[SeenAnswer] = Field(default_factory=list)
    decisions: list[DecisionAnswer] = Field(default_factory=list)


class ReasonVerdict(BaseModel):
    id: str
    states_why: bool


class ReasonCheckAnswer(BaseModel):
    verdicts: list[ReasonVerdict]


class QuestionAnswer(BaseModel):
    question: str
    about: str = ""                  # the id of the finding it is about, or empty
    answer: str
    interviewer_checks: str = ""
    common_mistake: str = ""


class QuestionsAnswer(BaseModel):
    questions: list[QuestionAnswer]


class RewriteAnswer(BaseModel):
    answer: str


# ---------------------------------------------------------------- what we keep

class Passage(BaseModel):
    file: str
    start: int
    end: int
    quote: str


class Finding(Passage):
    id: str
    kind: FindingKind
    name: str
    reason: Passage | None = None


class ReadSummary(BaseModel):
    """What was read, kept with the findings so that a later step needs no second reading."""
    files: list[str] = Field(default_factory=list)
    blobs: dict[str, str] = Field(default_factory=dict)     # path -> GitHub's id of the file at that commit, to read it again
    secrets: list[dict] = Field(default_factory=list)        # [{"file": "...", "line": 3}]: never the value
    dropped_quotes: int = 0
    has_tests: bool = False
    numbers: list[str] = Field(default_factory=list)         # the numbers written in what was read (see algorithms/claims.py)
    phrases: list[str] = Field(default_factory=list)         # the "we measured" style phrases written in it


class ProjectFindings(BaseModel):
    findings: list[Finding] = Field(default_factory=list)
    read: ReadSummary = Field(default_factory=ReadSummary)


# ---------------------------------------------------------------- requests

class DescriptionAnswers(BaseModel):
    problem: str = Field(min_length=1, max_length=2000)
    my_part: str = Field(min_length=1, max_length=2000)
    tools_and_why: str = Field(min_length=1, max_length=2000)
    hardest_part: str = Field(default="", max_length=2000)
    result: str = Field(default="", max_length=2000)


class NewProject(BaseModel):
    kind: Literal["repo", "description"]
    repo: str = Field(default="", max_length=300)
    my_part: str = Field(default="", max_length=600)
    name: str = Field(default="", max_length=120)
    answers: DescriptionAnswers | None = None

    @model_validator(mode="after")
    def has_what_its_kind_needs(self) -> "NewProject":
        if self.kind == "repo" and not self.repo.strip():
            raise ValueError("Give the repository's address.")
        if self.kind == "description" and (not self.name.strip() or self.answers is None):
            raise ValueError("Give the project a name and answer the questions.")
        return self


class MoreQuestions(BaseModel):
    chain: ChainId


class MyReason(BaseModel):
    reason: str = Field(min_length=3, max_length=600)


# ---------------------------------------------------------------- answers to the screens

class RepoChoice(BaseModel):
    name: str
    full_name: str
    description: str
    language: str
    fork: bool
    pushed_at: str


class RepoList(BaseModel):
    repos: list[RepoChoice]


class ProjectCreated(BaseModel):
    project_id: UUID
    job_id: UUID


class ProjectSummary(BaseModel):
    id: UUID
    name: str
    kind: Literal["repo", "description"]
    repo_url: str | None = None
    questions: int = 0
    created_at: str


class ProjectList(BaseModel):
    projects: list[ProjectSummary]
    max_projects: int


class Link(BaseModel):
    text: str                       # "README.md, lines 3 to 5" or "From your answer: Tools and why"
    url: str | None = None          # built by code, always https://github.com/...; none for a description project


class FindingView(BaseModel):
    id: str
    kind: FindingKind
    name: str
    quote: str
    link: Link
    reason_quote: str = ""
    reason_link: Link | None = None


class QuestionView(BaseModel):
    id: UUID
    question: str
    answer: str
    interviewer_checks: str
    common_mistake: str
    label: Label | None = None
    links: list[Link] = Field(default_factory=list)
    my_reason: str | None = None
    can_give_reason: bool = False


class ChainView(BaseModel):
    id: ChainId
    title: str
    questions: list[QuestionView]
    more_allowed: bool


class JobState(BaseModel):
    id: UUID
    status: str
    stage: str
    error: str | None = None
    nothing_new: list[str] = Field(default_factory=list)      # chains this job asked for that got no new question


class SecretSeen(BaseModel):
    file: str
    line: int


class ProjectView(BaseModel):
    id: UUID
    name: str
    kind: Literal["repo", "description"]
    repo_url: str | None = None
    commit: str | None = None
    my_part: str = ""
    job: JobState | None = None
    files_read: list[str] = Field(default_factory=list)
    secrets: list[SecretSeen] = Field(default_factory=list)
    dropped_quotes: int = 0
    findings: list[FindingView] = Field(default_factory=list)
    chains: list[ChainView] = Field(default_factory=list)
    complete: bool = False               # every chain is written
    more_calls: int = 1                  # model calls one "Generate more" makes
    more_github_requests: int = 0
