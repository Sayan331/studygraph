"""Divide transcript credits across roadmap modules."""


def module_share(*, cap: int, roadmap_spent: int, module_spent: int, module_concepts: int, other_unprepared: list[int]) -> int:
    left = max(0, cap - roadmap_spent)
    if left == 0 or module_concepts <= 0:
        return 0
    others = [n for n in other_unprepared if n > 0]
    pool = left + module_spent
    everyone = module_concepts + sum(others)
    share = -(-pool * module_concepts // everyone)
    share = max(1, min(share, pool - len(others)))
    return max(0, min(left, share - module_spent))


def apply_ratings(own: dict[str, dict[str, float]], ratings: dict[str, dict[str, int]], weights: list[float],
                  floor: dict[str, float]) -> dict[str, dict[str, float]]:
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
