"""
profile.py - data shapes for the learner: intake form, follow-up questions, learner profile.

Why this file exists:
- Intake: what the user submits to start a roadmap (checked by FastAPI before our code runs).
- ProfilerQuestions: the profiler's first pass - up to 4 questions when the intake is vague.
- LearnerProfile: the profiler's final verdict, used by the market analyst and architect.
The LLM's JSON is validated against these classes, so malformed output is caught immediately.
"""
from typing import Literal

from pydantic import BaseModel, Field

Goal = Literal["placement", "job_switch", "curiosity"]
Level = Literal["none", "beginner", "intermediate", "advanced"]
Depth = Literal["foundation", "core", "advanced"]


class Intake(BaseModel):
    """What the learner tells us when starting a roadmap."""

    topics: list[str] = Field(min_length=1, max_length=5, description="e.g. ['RAG'] or ['machine learning and AI']")
    goal: Goal = "placement"
    target_role: str = Field(default="", max_length=100, description="e.g. 'ML engineer', 'backend developer'")
    background: str = Field(default="", max_length=1000, description="Education and experience, in the learner's words")
    weekly_hours: int = Field(default=10, ge=1, le=80)
    preferred_channels: list[str] = Field(default_factory=list, max_length=10, description="YouTube channel names or @handles")
    known_topics: list[str] = Field(default_factory=list, max_length=30, description="Topics the learner says they already know")


class ProfilerQuestions(BaseModel):
    """First pass: questions to ask only when the intake leaves something important unclear."""

    questions: list[str] = Field(default_factory=list, max_length=4)


class DomainLevel(BaseModel):
    """The learner's starting level in one domain, e.g. Python: beginner."""

    domain: str
    level: Level
    reason: str = Field(description="One line: what in the intake or answers led to this level")


class LearnerProfile(BaseModel):
    """Second pass: the profiler's final picture of the learner."""

    levels: list[DomainLevel] = Field(min_length=1)
    known_concepts: list[str] = Field(default_factory=list)
    target_depth: Depth
    weekly_minutes: int = Field(ge=30)
    assumptions: list[str] = Field(
        default_factory=list,
        description="Defaults the profiler chose where information was missing; shown to the user to correct",
    )