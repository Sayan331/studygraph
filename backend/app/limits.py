"""
limits.py - loads and checks config/limits.yaml (budgets and tuning numbers).

Why this file exists:
- Quotas (YouTube units, Supadata credits) and tuning numbers (chunk sizes, scoring weights) live in one
  YAML file anyone can edit. This module turns it into typed, validated objects, so a typo or a nonsense
  value (a negative cap, weights that do not add up) stops the app at startup with a clear message instead
  of causing a silent overspend later.
- `get_limits()` reads the file once and reuses the result.
"""
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

LIMITS_FILE = Path(__file__).resolve().parents[1] / "config" / "limits.yaml"


class YouTubeLimits(BaseModel):
    daily_unit_cap: int = Field(gt=0, le=10_000)
    channel_upload_cap: int = Field(gt=0, le=1_000)
    channel_refresh_days: int = Field(gt=0)
    search_fallback_per_roadmap: int = Field(ge=0, le=5)
    search_daily_cap: int = Field(ge=0, le=80)          # 80 x 100 units = the whole 8,000-unit cap


class WebSearchLimits(BaseModel):
    provider: Literal["tavily", "serper"]
    search_depth: Literal["basic", "advanced"] = "basic"     # Tavily: basic = 1 credit, advanced = 2 credits (docs.tavily.com/documentation/api-credits)
    monthly_cap: int = Field(ge=0)
    per_roadmap: int = Field(ge=0, le=50)
    results_per_search: int = Field(gt=0, le=20)
    timeout_seconds: float = Field(gt=0)


class RunLimits(BaseModel):
    eager_modules: int = Field(ge=1, le=20)


class ReviewLimits(BaseModel):
    video_retries_per_roadmap: int = Field(ge=0, le=10)


class GapFillLimits(BaseModel):
    transcripts_per_run: int = Field(ge=0, le=10)
    youtube_results: int = Field(gt=0, le=10)
    articles_per_concept: int = Field(gt=0, le=5)
    max_video_minutes: int = Field(gt=0, le=600)
    blocked_domains: list[str] = Field(default_factory=list)      # course-sales / paywalled hosts never used as articles
    preferred_domains: list[str] = Field(default_factory=list)    # official docs and engineering blogs, listed first and winning ties
    preferred_host_prefixes: list[str] = Field(default_factory=list)


class SupadataLimits(BaseModel):
    credit_cap: int = Field(ge=0)
    credit_cap_period: Literal["total", "monthly"]      # monthly = a billing cycle that restarts on `credit_reset_day`
    credit_reset_day: int = Field(default=1, ge=1, le=28)  # <= 28 so the day exists in every month
    transcripts_per_roadmap: int = Field(ge=0)
    credits_per_roadmap: int = Field(ge=0)
    transcripts_per_user_per_day: int = Field(ge=0)
    poll_interval_seconds: float = Field(gt=0)
    poll_timeout_seconds: float = Field(gt=0)


class FunnelLimits(BaseModel):
    chapter_only_per_resolve: int = Field(ge=0, le=20)
    unflagged_caption_weight: float = Field(gt=0, le=1)
    other_module_weight: float = Field(ge=0, le=1)
    rating_weights: list[float] = Field(min_length=4, max_length=4)    # what a video rating of 0, 1, 2, 3 is worth when buying
    rating_timeout_s: float = Field(gt=0, le=60)                       # the whole rating step, retries included; then similarity decides

    @field_validator("rating_weights")
    @classmethod
    def ratings_weigh_more_as_they_rise(cls, weights: list[float]) -> list[float]:
        if weights != sorted(weights) or weights[0] < 0 or weights[-1] > 1:
            raise ValueError("funnel.rating_weights must rise from 0 to 1")
        return weights


class ScoutLimits(BaseModel):
    top_k_per_concept: int = Field(gt=0, le=10)
    min_similarity: float = Field(gt=0, lt=1)


class ChunkingLimits(BaseModel):
    min_seconds: int = Field(gt=0)
    max_seconds: int = Field(gt=0)
    overlap_seconds: int = Field(ge=0)

    @model_validator(mode="after")
    def sizes_make_sense(self) -> "ChunkingLimits":
        if self.min_seconds > self.max_seconds:
            raise ValueError("chunking.min_seconds must not be larger than max_seconds")
        if self.overlap_seconds >= self.min_seconds:
            raise ValueError("chunking.overlap_seconds must be smaller than min_seconds")
        return self


class EmbeddingLimits(BaseModel):
    model: str = Field(min_length=1)
    dimensions: Literal[384]   # the vector(384) columns in 001_init.sql and 006 fix this
    batch_size: int = Field(gt=0, le=256)


class MapperLimits(BaseModel):
    retrieve_top_chunks: int = Field(gt=0, le=50)
    candidate_pool: int = Field(gt=0, le=1000)
    max_chunks_per_video: int = Field(gt=0, le=50)
    max_chunks_to_judge: int = Field(gt=0, le=50)
    min_coverage_for_segment: int = Field(ge=1, le=3)


class ScoringLimits(BaseModel):
    coverage: float = Field(ge=0, le=1)
    depth_match: float = Field(ge=0, le=1)
    clarity: float = Field(ge=0, le=1)
    preferred_channel: float = Field(ge=0, le=1)
    length_penalty_after_minutes: int = Field(gt=0)

    @model_validator(mode="after")
    def weights_add_up(self) -> "ScoringLimits":
        total = self.coverage + self.depth_match + self.clarity + self.preferred_channel
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"scoring weights must add up to 1, they add up to {total:g}")
        return self


class PathLimits(BaseModel):
    follow_up_max_minutes: int = Field(gt=0, le=60)
    follow_ups_per_concept: int = Field(ge=0, le=3)
    merge_gap_minutes: int = Field(ge=0, le=30)
    score_tie_margin: float = Field(ge=0, le=0.5)
    coverage_tie_margin: float = Field(default=0.25, ge=0, le=3)
    title_tie_margin: float = Field(default=0.05, ge=0, le=1)
    min_overlap_seconds: int = Field(gt=0, le=600)
    max_vetoes_per_concept: int = Field(ge=0, le=3)
    why_next_max_chars: int = Field(ge=40, le=1000)


class StudyTimeLimits(BaseModel):
    """How the study time of a concept is worked out. See app/algorithms/timing.py."""
    video_factor: float = Field(ge=1, le=5)
    reading_words_per_minute: int = Field(gt=0, le=1_000)
    technical_reading_factor: float = Field(ge=1, le=5)
    minutes_per_question: float = Field(ge=0, le=60)
    planned_minutes: dict[Literal["foundation", "core", "advanced"], int]


class PlannerLimits(BaseModel):
    """The area-by-area planner (the longer one). See app/algorithms/planner.py."""
    interview_ready_hours: float = Field(gt=0, le=500)    # most planned study hours of an interview-ready plan; an upper limit, not a target
    must_know_share: float = Field(gt=0, le=1)
    starter_areas: int = Field(ge=0, le=3)                # most starter areas, and most topics in one
    starter_topics: int = Field(ge=1, le=40)
    beginner_starter_areas: int = Field(ge=0, le=3)       # the same for a learner who says they are a beginner
    beginner_starter_topics: int = Field(ge=1, le=40)
    editor_repeat_similarity: float = Field(ge=0, le=1)   # two topics are one lesson only if their meaning vectors are this close
    editor_repeat_share: float = Field(ge=0, le=1)        # shares of the topics the editor was shown
    editor_off_subject_share: float = Field(ge=0, le=1)
    editor_removed_share: float = Field(ge=0, le=1)       # repeats and off-subject together
    editor_area_keep_share: float = Field(ge=0, le=1)     # an area keeps at least this share of its topics ...
    editor_area_keep_topics: int = Field(ge=0, le=40)     # ... and at least this many
    editor_max_missing: int = Field(ge=0, le=100)
    editor_unlink_share: float = Field(ge=0, le=1)        # share of the prerequisite links it may remove
    priority_rounds: int = Field(ge=1, le=10)             # how many times each topic is put in a group
    priority_group_size: int = Field(ge=4, le=20)
    priority_groups_per_call: int = Field(ge=1, le=200)
    step_attempts: int = Field(ge=1, le=5)
    details_batch: int = Field(ge=1, le=20)
    call_timeout_seconds: float = Field(gt=0, le=600)
    writing_timeout_seconds: float = Field(gt=0, le=900)  # steps where the model thinks before it answers
    strong_try_seconds: float = Field(ge=0, le=600)


class ProjectLimits(BaseModel):
    """Reading a learner's project and writing questions about it. See app/pipeline/project_runner.py."""
    max_projects: int = Field(ge=0, le=100)
    max_files: int = Field(ge=1, le=55)                  # 60 GitHub requests an hour without a token, 3 to 4 of them are not files
    max_file_bytes: int = Field(gt=0, le=1_000_000)
    total_chars: int = Field(gt=0, le=350_000)           # about 100,000 tokens at most
    file_chars: int = Field(gt=0, le=100_000)
    doc_chars: int = Field(gt=0, le=100_000)
    quote_chars: int = Field(ge=40, le=1_000)
    max_technologies: int = Field(ge=1, le=50)
    max_concepts: int = Field(ge=1, le=50)
    max_decisions: int = Field(ge=1, le=50)
    questions_per_chain: int = Field(ge=1, le=10)
    max_questions_per_chain: int = Field(ge=1, le=50)
    similar_question: float = Field(gt=0, le=1)


class CoreLimits(BaseModel):
    """Subject cores: prepared subjects that are copied into roadmaps. See app/db/core_repo.py."""
    unsure_similarity: float = Field(gt=0, le=1)          # a subject name this close to an accepted name is asked about
    overlap_similarity: float = Field(gt=0, le=1)         # topics of two cores this close must be decided before publishing
    check_months_stable: int = Field(ge=1, le=60)         # when a published core should be looked at again
    check_months_fast: int = Field(ge=1, le=60)


class CallEstimate(BaseModel):
    light: int = Field(ge=0, le=1_000)
    strong: int = Field(ge=0, le=100)


class CallEstimates(BaseModel):
    old: CallEstimate
    new: CallEstimate
    personal: CallEstimate


class SubjectLimits(BaseModel):
    """The subject form. See app/algorithms/subjects.py, app/algorithms/stages.py and app/algorithms/personal.py."""
    max_subjects: int = Field(ge=1, le=30)
    max_raised: int = Field(ge=0, le=30)
    max_added: int = Field(ge=0, le=30)
    stages_per_day: int = Field(ge=1, le=200)               # subjects one learner's builds may plan a day (copies do not count)
    calls: CallEstimates                                    # estimates shown beside the Build button


class PackLimits(BaseModel):
    """The prompt pack: notes written in the learner's own chat and pasted back. See app/algorithms/pack.py."""
    topics_per_part: int = Field(ge=1, le=20)
    max_upload_bytes: int = Field(ge=1_000, le=2_000_000)   # one pasted answer or file
    max_topics_per_upload: int = Field(ge=1, le=100)
    link_timeout_s: int = Field(ge=1, le=60)                # one page link
    links_total_timeout_s: int = Field(ge=1, le=300)        # all the links of one upload together
    max_redirects: int = Field(ge=0, le=10)
    uploads_per_user_per_day: int = Field(ge=1, le=1000)
    youtube_checks_per_day: int = Field(ge=1, le=5000)      # each check is 1 YouTube quota unit


class RateLimits(BaseModel):
    """Requests per minute (in memory). See app/ratelimit.py and app/api/throttle.py."""
    public_per_ip: int = Field(gt=0, le=10_000)
    read_per_user: int = Field(gt=0, le=10_000)
    job_per_user: int = Field(gt=0, le=1_000)


class PerUserLimits(BaseModel):
    """What one learner may spend of the shared quotas. Enforced when a job is admitted: app/quota.py."""
    roadmaps_per_day: int = Field(ge=0, le=1_000)
    generate_jobs_per_day: int = Field(ge=0, le=10_000)
    jobs_per_day: int = Field(ge=0, le=10_000)
    question_jobs_per_day: int = Field(ge=0, le=10_000)
    running_jobs: int = Field(ge=1, le=20)
    stuck_after_minutes: int = Field(ge=1, le=240)
    supadata_credits_per_cycle: int = Field(ge=0, le=1_000)
    web_searches_per_day: int = Field(ge=0, le=1_000)
    youtube_searches_per_day: int = Field(ge=0, le=1_000)


class Limits(BaseModel):
    youtube: YouTubeLimits
    web_search: WebSearchLimits
    gap_fill: GapFillLimits
    run: RunLimits
    review: ReviewLimits
    supadata: SupadataLimits
    funnel: FunnelLimits
    scout: ScoutLimits
    chunking: ChunkingLimits
    embedding: EmbeddingLimits
    mapper: MapperLimits
    scoring: ScoringLimits
    path: PathLimits
    study_time: StudyTimeLimits
    planner: PlannerLimits
    projects: ProjectLimits
    cores: CoreLimits
    subjects: SubjectLimits
    pack: PackLimits
    rate_limits: RateLimits
    per_user: PerUserLimits


def load_limits(path: Path = LIMITS_FILE) -> Limits:
    """Read and validate a limits file (a different path is used by tests)."""
    with path.open(encoding="utf-8") as f:
        return Limits.model_validate(yaml.safe_load(f) or {})


@lru_cache
def get_limits() -> Limits:
    return load_limits()
