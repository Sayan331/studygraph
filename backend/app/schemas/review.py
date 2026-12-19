"""
review.py - data shapes for the reviewer's audit and the saved review record.

Why this file exists:
- `ReviewReport` is the strict shape the reviewer LLM must answer in; code validates it before anything is acted on.
- `ReviewRecord` is what is saved in `roadmaps.review` (migration 009): per round the issues found and what was done about them, and the
  "known gaps" still open at the end, which the learner is shown honestly instead of a hidden hole.
"""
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
    routed_to_gap_filler: list[str] = Field(default_factory=list)       # concept slugs sent to the gap filler this round
    video_retries: list[str] = Field(default_factory=list)              # article-only gaps retried for a VIDEO this round (max per roadmap in limits.yaml)
    filled: dict[str, str] = Field(default_factory=dict)                 # slug -> stage that gave it something
    model: str = ""
    failed: str = ""                                                      # set if the reviewer call itself failed


class ReviewRecord(BaseModel):
    rounds: list[ReviewRound] = Field(default_factory=list)
    known_gaps: list[ReviewIssue] = Field(default_factory=list)          # issues still open after the last round
