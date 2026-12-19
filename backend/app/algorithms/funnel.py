"""
funnel.py - picks which videos are worth spending transcript credits on (pure function, no network).

Why this file exists:
- The scout finds a few candidate videos per concept, but a transcript costs a scarce Supadata credit
  (at most 6 fetches per roadmap). A video that serves 5 concepts is worth far more than five
  videos that serve one each, so we choose with a greedy "cover the most value" rule.
- "LLMs judge, code computes": the choice is an algorithm, not a model's opinion.

The rule:
- `scores[concept][video]` is the scout's relevance score (> 0) of a candidate video for a concept.
- Videos already in our cache are FREE: they are always used and never count against the budget.
- Then, repeatedly, take the not-yet-cached video with the biggest "gain" = how much it improves the best known
  score of each concept (a concept with nothing yet gains its whole score), until the budget is used or no
  video adds anything. Ties go to the smaller video id, so the result is deterministic.
"""
from dataclasses import dataclass, field


@dataclass
class FunnelResult:
    fetch: list[str]                                     # videos to download now (len <= budget), best first
    use_cached: list[str]                                # cached videos that are candidates (free)
    covered: set[str] = field(default_factory=set)       # concepts with at least one usable video
    uncovered: set[str] = field(default_factory=set)     # concepts that stay without a video


def select_videos(scores: dict[str, dict[str, float]], cached: set[str], budget: int) -> FunnelResult:
    if budget < 0:
        raise ValueError("budget cannot be negative")
    best = {concept: 0.0 for concept in scores}          # best score so far per concept
    candidates = {v for per in scores.values() for v, s in per.items() if s > 0}

    use_cached = sorted(candidates & cached)
    for concept, per in scores.items():
        for video in use_cached:
            best[concept] = max(best[concept], per.get(video, 0.0))

    fetch: list[str] = []
    pool = candidates - cached
    while len(fetch) < budget and pool:
        def gain(video: str) -> float:
            return sum(max(0.0, per.get(video, 0.0) - best[c]) for c, per in scores.items())
        top = min(pool, key=lambda v: (-gain(v), v))
        if gain(top) <= 0:
            break
        fetch.append(top)
        pool.discard(top)
        for concept, per in scores.items():
            best[concept] = max(best[concept], per.get(top, 0.0))

    covered = {c for c, s in best.items() if s > 0}
    return FunnelResult(fetch=fetch, use_cached=use_cached, covered=covered, uncovered=set(scores) - covered)
