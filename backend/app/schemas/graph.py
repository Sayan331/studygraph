"""
graph.py - data shapes for market data and the knowledge graph.

Why this file exists:
- ConceptGraph is the contract between agents: the architect writes it, later agents attach
  resources to its concepts, the frontend draws it. Everything refers to it.
- Concepts and modules are named by slugs (e.g. 'rag.chunking'); the database assigns real IDs
  when saving. LLMs repeat meaningful names reliably, random IDs not.
- ConceptGraph checks its own references (duplicate slugs, edges to unknown concepts...).
  Its error messages are written to be sent back to the LLM so it can fix its output.
- Cycle detection lives in algorithms/toposort.py, not here, so it can be tested on its own.

Edge direction: source -> target. For 'prerequisite' it means "learn source before target".

SkillWeight.category (added after reviewing the first market output): job descriptions list
tools, interviews test fundamentals; separating them stops trendy tools drowning out concepts.
"""
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Depth = Literal["foundation", "core", "advanced"]
EdgeKind = Literal["prerequisite", "uses", "part_of", "alternative_to"]
Trend = Literal["rising", "stable", "falling"]
SkillCategory = Literal["fundamental", "tool", "practice"]

# lowercase words joined by '.', '-' or '_', e.g. 'rag.chunking', 'vector-db', 'python_basics'
SLUG_PATTERN = r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$"


# ---------- Market ----------

class SkillWeight(BaseModel):
    skill: str
    category: SkillCategory = Field(
        description="fundamental = concept tested in interviews; tool = library/framework; practice = MLOps, deployment, design"
    )
    weight: float = Field(ge=0, le=1, description="How much it matters for this role and level, 0-1")
    trend: Trend = "stable"
    note: str = ""


class MarketSnapshot(BaseModel):
    domain: str
    skills: list[SkillWeight] = Field(min_length=1, max_length=40)
    verified: bool = Field(default=False, description="False = model knowledge only, no live sources checked")
    sources: list[str] = Field(default_factory=list)


# ---------- Knowledge graph ----------

class InterviewQuestion(BaseModel):
    question: str
    follow_ups: list[str] = Field(default_factory=list, max_length=3)
    strong_answer_includes: list[str] = Field(default_factory=list, max_length=5)


class Module(BaseModel):
    slug: str = Field(pattern=SLUG_PATTERN, max_length=60)
    title: str = Field(min_length=1, max_length=120)


class Concept(BaseModel):
    slug: str = Field(pattern=SLUG_PATTERN, max_length=80)
    title: str = Field(min_length=1, max_length=120)
    module: str = Field(pattern=SLUG_PATTERN, description="Slug of the module this concept belongs to")
    level: Depth
    description: str = Field(min_length=1)
    why_it_matters: str = Field(min_length=1)
    relates_to_summary: str = Field(min_length=1)
    key_terms: list[str] = Field(default_factory=list, max_length=10)
    interview_questions: list[InterviewQuestion] = Field(default_factory=list, max_length=4)
    est_minutes: int = Field(ge=5, le=600)
    market_weight: float = Field(default=0.5, ge=0, le=1)


class Edge(BaseModel):
    source: str
    target: str
    kind: EdgeKind


class ConceptGraph(BaseModel):
    modules: list[Module] = Field(min_length=1, max_length=20)
    concepts: list[Concept] = Field(min_length=1, max_length=80)  # broad topics are split per module in
    edges: list[Edge] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_references(self) -> "ConceptGraph":
        """Every reference must point at something that exists; slugs must be unique."""
        problems: list[str] = []

        module_slugs = [m.slug for m in self.modules]
        concept_slugs = [c.slug for c in self.concepts]
        modules, concepts = set(module_slugs), set(concept_slugs)

        if len(modules) != len(module_slugs):
            problems.append("Module slugs must be unique.")
        duplicates = sorted({s for s in concept_slugs if concept_slugs.count(s) > 1})
        if duplicates:
            problems.append(f"Duplicate concept slugs: {duplicates}.")

        for c in self.concepts:
            if c.module not in modules:
                problems.append(f"Concept '{c.slug}' names unknown module '{c.module}'.")

        used_modules = {c.module for c in self.concepts}
        for m in module_slugs:
            if m not in used_modules:
                problems.append(f"Module '{m}' has no concepts.")

        for e in self.edges:
            if e.source not in concepts or e.target not in concepts:
                problems.append(f"Edge '{e.source}' -> '{e.target}' uses a concept that does not exist.")
            if e.source == e.target:
                problems.append(f"Edge '{e.source}' points to itself.")

        if problems:
            raise ValueError(" ".join(problems))
        return self