"""Review completed roadmap modules."""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from app.agents.reviewer import ReviewResult
from app.limits import get_limits
from app.llm.gateway import LLMError
from app.schemas.path import PathView
from app.schemas.profile import LearnerProfile
from app.schemas.review import ReviewIssue, ReviewRecord, ReviewRound

log = logging.getLogger("studygraph.review")

MAX_ROUNDS = 2
MIN_ROUTED_SEVERITY = 2
VIDEO_STAGES = ("library", "youtube_search")


class ReviewStore(Protocol):
    async def load_path(self, roadmap_id: str, user_id: str) -> PathView | None: ...
    async def load_context(self, roadmap_id: str, user_id: str) -> tuple[LearnerProfile | None, list[str]]: ...
    async def save_review(self, roadmap_id: str, record: ReviewRecord) -> None: ...


@dataclass
class ReviewDeps:
    store: ReviewStore
    review: Callable[[LearnerProfile | None, list[str], PathView], Awaitable[ReviewResult]]
    fill: Callable[..., Awaitable[dict[str, str]]]
    rebuild: Callable[[str], Awaitable[None]]


def routable(issues: list[ReviewIssue], path: PathView) -> list[ReviewIssue]:
    steps = {s.concept_slug: s for s in path.steps}
    out: list[ReviewIssue] = []
    for item in issues:
        step = steps.get(item.concept_slug)
        if item.kind == "gap" and item.severity >= MIN_ROUTED_SEVERITY and step is not None and not step.segments and not step.fallback:
            out.append(item)
    return out


def video_retryable(issues: list[ReviewIssue], path: PathView, limit: int) -> list[ReviewIssue]:
    """Find severe gaps that may benefit from another video."""
    steps = {s.concept_slug: s for s in path.steps}
    out: list[ReviewIssue] = []
    for item in issues:
        step = steps.get(item.concept_slug)
        if (len(out) < limit and item.kind == "gap" and item.severity >= 3 and step is not None and not step.segments
                and step.fallback and all(f.kind == "article" for f in step.fallback) and item.concept_slug not in {o.concept_slug for o in out}):
            out.append(item)
    return out


def built_only(path: PathView) -> PathView:
    """Keep modules whose steps are all built."""
    ready: dict[str, bool] = {}
    for step in path.steps:
        ready[str(step.module_id)] = ready.get(str(step.module_id), True) and step.built
    return PathView(roadmap_id=path.roadmap_id, steps=[s for s in path.steps if ready[str(s.module_id)]])


async def review_path(deps: ReviewDeps, *, roadmap_id: str, user_id: str, max_rounds: int = MAX_ROUNDS) -> ReviewRecord:
    record = ReviewRecord()
    max_rounds = max(1, min(max_rounds, MAX_ROUNDS))
    leftover: list[ReviewIssue] = []
    retries_left = get_limits().review.video_retries_per_roadmap
    for number in range(1, max_rounds + 1):
        path = await deps.store.load_path(roadmap_id, user_id)
        if path is None:
            raise LookupError("roadmap not found")
        path = built_only(path)
        if not path.steps:
            record.rounds.append(ReviewRound(round=number, failed="nothing_built: no module is built yet, so there is nothing to review"))
            break
        profile, topics = await deps.store.load_context(roadmap_id, user_id)
        this = ReviewRound(round=number)
        record.rounds.append(this)
        try:
            result = await deps.review(profile, topics, path)
        except (LLMError, ValueError) as err:
            this.failed = f"{getattr(err, 'kind', 'invalid_answer')}: review skipped"
            log.warning("review round %d failed: %s", number, err)
            break
        this.verdict, this.issues, this.model = result.verdict, result.issues, result.model
        leftover = list(result.issues)
        todo = routable(result.issues, path)
        retry = video_retryable(result.issues, path, retries_left)
        if not todo and not retry:
            break
        retries_left -= len(retry)
        by_slug = {s.concept_slug: s for s in path.steps}
        this.routed_to_gap_filler = [i.concept_slug for i in todo]
        this.video_retries = [i.concept_slug for i in retry]
        touched: set[str] = set()
        for items, video_only in ((todo, False), (retry, True)):
            modules: dict[str, set[str]] = {}
            for item in items:
                step = by_slug[item.concept_slug]
                modules.setdefault(str(step.module_id), set()).add(str(step.concept_id))
            for module_id, ids in modules.items():
                this.filled.update(await deps.fill(module_id, ids, video_only=video_only))
                touched.add(module_id)
        for module_id in sorted(touched):
            await deps.rebuild(module_id)
        cleared = {slug for slug, stage in this.filled.items() if stage in VIDEO_STAGES}
        leftover = [i for i in result.issues if not (i.kind == "gap" and i.concept_slug in cleared)]
    record.known_gaps = leftover
    await deps.store.save_review(roadmap_id, record)
    return record
