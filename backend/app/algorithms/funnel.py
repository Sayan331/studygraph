"""Choose videos worth spending transcript credits on."""
from dataclasses import dataclass, field


@dataclass
class FunnelResult:
    fetch: list[str]
    use_cached: list[str]
    chapters: list[str] = field(default_factory=list)
    covered: set[str] = field(default_factory=set)
    uncovered: set[str] = field(default_factory=set)


def select_videos(scores: dict[str, dict[str, float]], cached: set[str], budget: int,
                  chapter_only: set[str] | frozenset[str] = frozenset(), chapter_budget: int = 0) -> FunnelResult:
    if budget < 0 or chapter_budget < 0:
        raise ValueError("budgets cannot be negative")
    best = {concept: 0.0 for concept in scores}
    candidates = {v for per in scores.values() for v, s in per.items() if s > 0}

    use_cached = sorted(candidates & cached)
    for concept, per in scores.items():
        for video in use_cached:
            best[concept] = max(best[concept], per.get(video, 0.0))

    fetch: list[str] = []
    chapters: list[str] = []
    pool = candidates - cached
    while pool:
        # a video may only be chosen while its own kind of slot is free
        pool = {v for v in pool if (len(chapters) < chapter_budget if v in chapter_only else len(fetch) < budget)}
        if not pool:
            break
        def gain(video: str) -> float:
            return sum(max(0.0, per.get(video, 0.0) - best[c]) for c, per in scores.items())
        top = min(pool, key=lambda v: (-gain(v), v))
        if gain(top) <= 0:
            break
        (chapters if top in chapter_only else fetch).append(top)
        pool.discard(top)
        for concept, per in scores.items():
            best[concept] = max(best[concept], per.get(top, 0.0))

    covered = {c for c, s in best.items() if s > 0}
    return FunnelResult(fetch=fetch, chapters=chapters, use_cached=use_cached, covered=covered, uncovered=set(scores) - covered)
