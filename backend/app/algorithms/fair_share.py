"""
fair_share.py - how one roadmap's transcript credits are divided between its modules, and which video to buy next (pure functions).

Why this file exists:
- A roadmap may only spend `supadata.credits_per_roadmap` credits. Without a share, whichever modules are prepared first take everything.
- "LLMs judge, code computes": the share and the choice are arithmetic on the scout's scores, never a model's opinion.

The share of the module being prepared:
  pool  = credits the roadmap has left + credits this module itself already spent (so a retry does not earn a second share)
  share = ceil(pool x concepts in this module / concepts in all modules not yet prepared, this one included),
          at least 1, and at most the pool minus one credit for each other module not yet prepared
  may still spend = share - already spent by this module, never more than the roadmap has left
A module that is prepared and did not use its share is no longer counted, so what it left is divided among the modules still to come.

The next video to buy: the one with the largest sum of similarity over this module's concepts that have no video, plus a smaller part
(`other_weight`) of the same sum over other modules' concepts without one, because their transcripts are reused for free later.
It must help at least one concept of this module. Ties go to the shorter video, then the smaller id, so the result is deterministic.
"""


def module_share(*, cap: int, roadmap_spent: int, module_spent: int, module_concepts: int, other_unprepared: list[int]) -> int:
    """Credits this module may still spend. `other_unprepared` = the number of concepts in each OTHER module not yet prepared."""
    left = max(0, cap - roadmap_spent)
    if left == 0 or module_concepts <= 0:
        return 0
    others = [n for n in other_unprepared if n > 0]
    pool = left + module_spent
    everyone = module_concepts + sum(others)
    share = -(-pool * module_concepts // everyone)              # ceil without floating point
    share = max(1, min(share, pool - len(others)))
    return max(0, min(left, share - module_spent))


def apply_ratings(own: dict[str, dict[str, float]], ratings: dict[str, dict[str, int]], weights: list[float],
                  floor: dict[str, float]) -> dict[str, dict[str, float]]:
    """Turn the scout's similarity scores into buying scores using a model's ratings of the videos (`ratings`: {video: {concept: 0-3}}).
    A score is multiplied by the weight of its rating; a concept the model did not list for a rated video is rating 0; a video the model did
    not answer about counts as rating 1 ("cannot tell"). A pair the model rates 2 or 3 counts even when similarity did not list it, with the
    video's `floor` score."""
    out: dict[str, dict[str, float]] = {}
    for concept, per_video in own.items():
        scores = {video: score * weights[ratings[video].get(concept, 0) if video in ratings else 1] for video, score in per_video.items()}
        for video, rated in ratings.items():
            if video not in scores and video in floor and rated.get(concept, 0) >= 2:
                scores[video] = floor[video] * weights[rated[concept]]
        out[concept] = scores
    return out


def choose_video(own: dict[str, dict[str, float]], others: dict[str, dict[str, float]], durations: dict[str, int], eligible: set[str],
                 other_weight: float) -> str | None:
    """`own` / `others`: {concept without a video: {video id: score}} for this module / for other modules. `eligible`: videos that would
    cost a credit and were not tried yet. None when no eligible video helps this module."""
    totals: dict[str, float] = {}
    for per_video in own.values():
        for video, score in per_video.items():
            if video in eligible and score > 0:
                totals[video] = totals.get(video, 0.0) + score
    if not totals:
        return None
    for per_video in others.values():
        for video, score in per_video.items():
            if video in totals:
                totals[video] += other_weight * score
    return min(totals, key=lambda v: (-round(totals[v], 6), durations.get(v, 0), v))
