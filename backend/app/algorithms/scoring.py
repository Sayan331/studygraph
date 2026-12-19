"""
scoring.py - the segment score formula and its depth rule (pure functions, no network).

Why this file exists: lists scoring as its own algorithm module. It was written inside `segments.py` during; moves it
here unchanged (same code, same tests) because the set cover and the educator also need the score and the depth rule.
  score = w_cov * coverage/3 + w_depth * depth_match + w_clar * clarity/3 + w_pref * preferred_channel - length_penalty
Weights come from config/limits.yaml. depth_match is 1 when the video's depth fits the learner level of the concept
(foundation->intro, core->working, advanced->interview), 0.5 one step away, 0 two steps. The length penalty is 0.01 per minute beyond
`length_penalty_after_minutes`, at most 0.2.
"""
from app.limits import ScoringLimits, get_limits
from app.schemas.graph import Depth
from app.schemas.mapping import JudgedDepth

DEPTH_ORDER: list[JudgedDepth] = ["intro", "working", "interview"]
LEVEL_TO_DEPTH: dict[Depth, JudgedDepth] = {"foundation": "intro", "core": "working", "advanced": "interview"}


def depth_match(video_depth: JudgedDepth, level: Depth) -> float:
    distance = abs(DEPTH_ORDER.index(video_depth) - DEPTH_ORDER.index(LEVEL_TO_DEPTH[level]))
    return {0: 1.0, 1: 0.5}.get(distance, 0.0)


def score_segment(coverage: float, depth: JudgedDepth, clarity: float, preferred: bool, level: Depth,
                  length_s: float, weights: ScoringLimits | None = None) -> float:
    w = weights or get_limits().scoring
    over_minutes = max(0.0, length_s / 60 - w.length_penalty_after_minutes)
    penalty = min(0.2, 0.01 * over_minutes)
    value = (w.coverage * coverage / 3 + w.depth_match * depth_match(depth, level) + w.clarity * clarity / 3
             + (w.preferred_channel if preferred else 0.0) - penalty)
    return round(max(0.0, value), 4)
