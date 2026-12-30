"""Data models for review."""
from typing import Literal

from pydantic import BaseModel, Field

IssueKind = Literal["gap", "shallow_coverage", "missing_concept", "wrong_order", "missing_follow_up", "contradiction"]


class ReviewIssue(BaseModel):
    kind: IssueKind
    concept_slug: str = Field(default="", description="The affected concept's exact slug; empty only for missing_concept")
    description: str = Field(max_length=800, description="What a strict interviewer would object to, in one or two sentences")
    severity: int = Field(ge=1, le=3, description="3 = would fail the candidate in an interview, 1 = nice to fix")


class ReviewReport(BaseModel):
    verdict: str = Field(max_length=2000, description="Two sentences: is this path interview-ready, and what is the biggest risk?")
    issues: list[ReviewIssue] = Field(default_factory=list)


class ReviewRound(BaseModel):
    round: int
    verdict: str = ""
    issues: list[ReviewIssue] = Field(default_factory=list)
    routed_to_gap_filler: list[str] = Field(default_factory=list)
    video_retries: list[str] = Field(default_factory=list)
    filled: dict[str, str] = Field(default_factory=dict)
    model: str = ""
    failed: str = ""


class ReviewRecord(BaseModel):
    rounds: list[ReviewRound] = Field(default_factory=list)
    known_gaps: list[ReviewIssue] = Field(default_factory=list)
