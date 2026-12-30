"""Merge and score video segments."""
from dataclasses import dataclass

from app.algorithms.scoring import DEPTH_ORDER, score_segment
from app.limits import MapperLimits, ScoringLimits, get_limits
from app.schemas.graph import Depth
from app.schemas.mapping import ChunkVerdict, JudgedDepth, Segment

MAX_GAP_SECONDS = 5.0           # chunks this close together (or overlapping) are one stretch


@dataclass
class JudgedChunk:
    youtube_id: str
    start_s: float
    end_s: float
    verdict: ChunkVerdict
    preferred_channel: bool = False
    low_confidence: bool = False


def merge_and_score(chunks: list[JudgedChunk], level: Depth, limits: MapperLimits | None = None,
                    weights: ScoringLimits | None = None, max_segments: int = 3) -> list[Segment]:
    """Return the best segments, or an empty list for a gap."""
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
