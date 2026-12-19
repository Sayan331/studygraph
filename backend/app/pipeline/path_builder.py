"""
path_builder.py - build the ordered path for one module: choose segments (set cover), let the educator write and veto, save.

Why this file exists:
- It is the body of the `build_path` job. Steps, in order:
    1. choose segments with the set cover over the concepts' candidates (code only, no LLM);
    2. ONE educator call for the module: a `why_next` line per step and at most one validated veto per concept;
    3. apply vetoes (next best takes over, or the concept becomes a gap), save `chosen_segments`, `gap`, `why_next`, `built_at`.
- The educator improves a path but never blocks it: if its call fails, the path is saved without `why_next` lines and the job counts
  `educator_failed`. In a zero-budget run (`STUDYGRAPH_ZERO_BUDGET=1`) the educator is refused loudly instead.
- Order is whatever `path_steps.position` already says (computed in code at planning time); nothing here reorders it.
- Counts (all integers, computed in Python): steps, gaps, follow-ups, shared stretches, educator vetoes and the veto rate in percent
  (`educator_veto_rate_percent`): the first judge-quality signal.
"""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from app.agents.educator import EducatorInput, EducatorResult, run_educator
from app.algorithms.set_cover import ConceptCandidates, apply_veto, choose_segments, merged_candidates, refresh_sharing
from app.db.path_repo import ModuleInput, SavedStep
from app.ingestion.embedder import Embedder
from app.ingestion.ledger import BudgetExceeded, zero_budget
from app.limits import get_limits
from app.llm.gateway import LLMError
from app.schemas.path import PathSegment, VideoInfo

log = logging.getLogger("studygraph.path")

Educator = Callable[..., Awaitable[EducatorResult]]


class BuildError(Exception):
    def __init__(self, message: str, kind: str = "build"):
        super().__init__(message)
        self.kind = kind


class PathStore(Protocol):
    async def load_module(self, roadmap_id: str, user_id: str, module_id: str) -> ModuleInput | None: ...
    async def load_videos(self, youtube_ids: list[str]) -> dict[str, VideoInfo]: ...
    async def save_steps(self, roadmap_id: str, steps: list[SavedStep]) -> None: ...


@dataclass
class PathDeps:
    store: PathStore
    provider: str
    api_key: str
    educator: Educator = run_educator
    embedder: Embedder | None = None       # compares video titles with the concept (tie-break); None = no title information


async def _title_similarity(embedder: Embedder | None, module: ModuleInput, videos: dict[str, VideoInfo],
                            counts: dict[str, int]) -> dict[str, dict[str, float]]:
    """{concept slug: {youtube_id: cosine(video title, concept)}} for the tie-break. Any failure only means no title information."""
    if embedder is None or not videos:
        return {}
    try:
        ids = sorted(videos)
        vectors = await embedder.embed([f"{s.title}. {s.description}" for s in module.steps] + [videos[v].title for v in ids])
    except Exception as err:                                   # an embedding problem must never stop a path
        counts["title_similarity_failed"] = 1
        log.warning("title similarity skipped: %s", err)
        return {}
    concept_vectors, title_vectors = vectors[:len(module.steps)], dict(zip(ids, vectors[len(module.steps):]))
    return {s.slug: {v: sum(a * b for a, b in zip(cv, tv)) for v, tv in title_vectors.items()} for s, cv in zip(module.steps, concept_vectors)}


async def build_path(deps: PathDeps, *, roadmap_id: str, user_id: str, module_id: str,
                     on_stage: Callable[[str], Awaitable[None]] | None = None) -> dict[str, int]:
    async def stage(name: str) -> None:
        if on_stage:
            await on_stage(name)

    limits = get_limits().path
    module = await deps.store.load_module(roadmap_id, user_id, module_id)
    if module is None:
        raise BuildError("Module not found in this roadmap.", "not_found")
    if not module.steps or not any(s.resolved for s in module.steps):
        raise BuildError("This module has not been resolved yet: run POST /roadmaps/{id}/resolve for it first.", "not_resolved")

    await stage("choosing")
    candidates = [ConceptCandidates(s.slug, s.candidates) for s in module.steps]
    counts: dict[str, int] = {"steps": len(module.steps), "educator_called": 0, "educator_failed": 0}
    all_ids = sorted({c.youtube_id for s in module.steps for c in s.candidates})
    all_videos = await deps.store.load_videos(all_ids)
    title_sim = await _title_similarity(deps.embedder, module, all_videos, counts)
    chosen = choose_segments(candidates, limits, title_sim)
    merged = merged_candidates(candidates, limits)          # a veto promotes from the merged ranges, never from the raw pieces
    shown_ids = {seg.youtube_id for segs in chosen.values() for seg in segs}
    videos = {v: info for v, info in all_videos.items() if v in shown_ids}

    await stage("educating")
    result = EducatorResult()
    inputs = [EducatorInput(s.slug, s.title, s.level, s.description, s.est_minutes, chosen[s.slug], not chosen[s.slug]) for s in module.steps]
    if zero_budget():                                           # an LLM call spends a free-tier request: refuse in a no-spend run
        raise BudgetExceeded("llm_educator_calls", 0, 1, 0)
    try:
        counts["educator_called"] = 1
        result = await deps.educator(module.profile, module.title, inputs, videos, provider=deps.provider, api_key=deps.api_key)
    except (LLMError, ValueError) as err:                       # ValueError covers pydantic validation errors
        counts["educator_failed"] = 1
        log.warning("educator skipped for module %s: %s", module_id, err)

    await stage("saving")
    vetoed: dict[str, PathSegment] = {}
    for slug, (ref, reason) in result.vetoes.items():
        new, gone = apply_veto(slug, chosen[slug], merged[slug], ref, reason, limits)
        if gone is not None:
            chosen[slug], vetoed[slug] = new, gone
        else:                                                   # reconcile() already checked the ref: this is only a safety net
            result.vetoes_rejected += 1
    chosen = refresh_sharing(chosen)
    saved = [SavedStep(s.concept_id, chosen[s.slug] + ([vetoed[s.slug]] if s.slug in vetoed else []), gap=not chosen[s.slug],
                       why_next=result.why_next.get(s.slug, ""),
                       fallback=[] if chosen[s.slug] else s.fallback) for s in module.steps]
    await deps.store.save_steps(roadmap_id, saved)

    shown = [seg for segs in chosen.values() for seg in segs]
    counts.update(
        steps_with_segments=sum(1 for segs in chosen.values() if segs), gaps=sum(1 for segs in chosen.values() if not segs),
        follow_ups=sum(1 for seg in shown if seg.role == "follow_up"),
        shared_stretches=len({seg.ref for seg in shown if seg.shared_with}),
        watch_minutes=round(sum((seg.end_s - seg.start_s) for seg in {seg.ref: seg for seg in shown if seg.role == "primary"}.values()) / 60),
        why_next_written=len(result.why_next), educator_segments_reviewed=result.segments_reviewed,
        educator_vetoes=len(vetoed), educator_vetoes_rejected=result.vetoes_rejected,
        educator_veto_rate_percent=round(100 * len(vetoed) / result.segments_reviewed) if result.segments_reviewed else 0)
    return counts
