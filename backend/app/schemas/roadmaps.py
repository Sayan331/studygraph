"""Data models for roadmaps."""
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.curated import PracticeItem
from app.schemas.graph import Depth, EdgeKind, InterviewQuestion
from app.schemas.jobs import LatestJob
from app.schemas.profile import LearnerProfile
from app.schemas.progress import ProgressSummary


class RoadmapCreated(BaseModel):
    """Answer to POST /roadmaps: the work runs in the background; poll GET /jobs/{job_id}."""

    roadmap_id: UUID
    job_id: UUID


class ModuleView(BaseModel):
    id: UUID
    title: str
    position: int


class ConceptView(BaseModel):
    id: UUID
    slug: str
    title: str
    module_id: UUID
    level: Depth
    description: str
    why_it_matters: str
    relates_to_summary: str
    key_terms: list[str]
    interview_questions: list[InterviewQuestion]
    est_minutes: int | None
    market_weight: float
    practice: list[PracticeItem] = Field(default_factory=list)


class EdgeView(BaseModel):
    source: str
    target: str
    kind: EdgeKind


class RoadmapView(BaseModel):
    id: UUID
    title: str
    topics: list[str]
    status: str
    learner_profile: LearnerProfile | None
    modules: list[ModuleView]
    concepts: list[ConceptView]
    edges: list[EdgeView]
    study_order: list[str]
    progress: ProgressSummary = Field(default_factory=ProgressSummary)
    latest_job: LatestJob | None = None
    is_sample: bool = False


class PrepareEstimate(BaseModel):
    """GET /roadmaps/{id}/prepare_estimate: what pressing "Prepare this module" can cost, an upper bound in Supadata credits."""

    steps: int
    already_prepared: bool
    max_credits: int
    roadmap_credits_left: int
    roadmap_credit_cap: int
    cycle_credits_left: int


class BuildPathRequest(BaseModel):
    """Body of POST /roadmaps/{id}/path: which module's path to build."""

    module_id: UUID


class FillGapsRequest(BaseModel):
    """Body of POST /roadmaps/{id}/fill_gaps: which module's gaps to fill."""

    module_id: UUID


class ResolveRequest(BaseModel):
    """Body of POST /roadmaps/{id}/resolve: which module to attach videos to."""

    module_id: UUID
