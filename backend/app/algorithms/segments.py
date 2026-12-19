"""
segments.py - merges judged chunks into video segments and scores them (pure functions, no network).

Why this file exists:
- The judge scores ~1-minute chunks; a learner wants "minute 12:10 to 15:40", not three separate chunks. Chunks of
  the same video that the judge rated as teaching the concept (coverage >= `min_coverage_for_segment`) and that touch
  or overlap in time are merged into one segment.
- The score is a formula in code:
    score = w_cov * coverage/3 + w_depth * depth_match + w_clar * clarity/3 + w_pref * preferred_channel - length_penalty
  Weights come from config/limits.yaml. depth_match is 1 when the video's depth fits the learner level of the concept
  (foundation->intro, core->working, advanced->interview), 0.5 one step away, 0 two steps. The length penalty is 0.01
  per minute beyond `length_penalty_after_minutes`, at most 0.2: a 40-minute segment is rarely the best answer.
- A concept with no segment at all gets `gap=True` (the UI shows a gap instead of a bad match).
"""
from dataclasses import dataclass

from app.limits import MapperLimits, ScoringLimits, get_limits
from app.schemas.graph import Depth
from app.schemas.mapping import ChunkVerdict, JudgedDepth, Segment

DEPTH_ORDER: list[JudgedDepth] = ["intro", "working", "interview"]
LEVEL_TO_DEPTH: dict[Depth, JudgedDepth] = {"foundation": "intro", "core": "working", "advanced": "interview"}
MAX_GAP_SECONDS = 5.0           # chunks this close together (or overlapping) are one stretch


@dataclass
class JudgedChunk:
    youtube_id: str
    start_s: float
    end_s: float
    verdict: ChunkVerdict
    preferred_channel: bool = False
    low_confidence: bool = False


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


def merge_and_score(chunks: list[JudgedChunk], level: Depth, limits: MapperLimits | None = None,
                    weights: ScoringLimits | None = None, max_segments: int = 3) -> list[Segment]:
    """Best `max_segments` segments for one concept, best first. Empty list = gap."""
    min_cov = (limits or get_limits().mapper).min_coverage_for_segment
    good = sorted((c for c in chunks if c.verdict.coverage >= min_cov), key=lambda c: (c.youtube_id, c.start_s, c.end_s))
    groups: list[list[JudgedChunk]] = []
    for chunk in good:
        last = groups[-1] if groups else None
        if last and last[-1].youtube_id == chunk.youtube_id and chunk.start_s <= max(c.end_s for c in last) + MAX_GAP_SECONDS:
            last.append(chunk)
        else:
            groups.append([chunk])

    segments = []
    for group in groups:
        weights_s = [max(c.end_s - c.start_s, 1.0) for c in group]
        total = sum(weights_s)
        coverage = sum(c.verdict.coverage * w for c, w in zip(group, weights_s)) / total
        clarity = sum(c.verdict.clarity * w for c, w in zip(group, weights_s)) / total
        depth_votes: dict[JudgedDepth, float] = {}
        for c, w in zip(group, weights_s):
            depth_votes[c.verdict.depth] = depth_votes.get(c.verdict.depth, 0.0) + w
        depth = max(DEPTH_ORDER, key=lambda d: (depth_votes.get(d, 0.0), -DEPTH_ORDER.index(d)))
        best = max(group, key=lambda c: (c.verdict.coverage, c.verdict.clarity))
        start, end = min(c.start_s for c in group), max(c.end_s for c in group)
        preferred = group[0].preferred_channel
        segments.append(Segment(
            youtube_id=group[0].youtube_id, start_s=start, end_s=end,
            score=score_segment(coverage, depth, clarity, preferred, level, end - start, weights),
            coverage=round(coverage, 2), depth=depth, clarity=round(clarity, 2), summary=best.verdict.summary,
            preferred_channel=preferred, low_confidence=any(c.low_confidence for c in group)))
    segments.sort(key=lambda s: (-s.score, s.youtube_id, s.start_s))
    return segments[:max_segments]
