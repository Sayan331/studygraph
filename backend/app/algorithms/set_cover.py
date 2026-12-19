"""
set_cover.py - choose which segments a module's learner actually watches: pure functions, no network.

Why this file exists:
- gives every concept its own best 3 segments. Concepts of one module often share a stretch of the same video ("1:16-4:00 explains
  tokens AND how text becomes IDs"), and a learner should watch that once, not twice. This is greedy weighted set cover:
  repeatedly pick the candidate stretch that covers the most still-uncovered concepts per minute (weighted by its score), until every
  concept that has any candidate is covered.
- Only verdicts we already hold are used: concept B counts as covered by a stretch when B has its own
  candidate segment in the same video overlapping it by at least `path.min_overlap_seconds`. No extra LLM calls.
- Each concept then gets one PRIMARY stretch (the best-scored chosen stretch that covers it, scored with that concept's own judgement) and
  up to `path.follow_ups_per_concept` FOLLOW-UPS: a short extra segment from a different video (at most `path.follow_up_max_minutes`).
- A concept with no candidate gets an empty list: a gap slot (the gap filler comes in).
- `apply_veto` handles the educator removing one segment: the next best takes over, or the concept becomes a gap. The veto reason is kept.
Everything is deterministic: the same input in any order gives the same output (counts and choices are code's job).
"""
from dataclasses import dataclass

from app.limits import PathLimits, get_limits
from app.schemas.mapping import Segment
from app.schemas.path import PathSegment

MIN_MINUTES = 0.5               # a 10-second stretch must not look infinitely efficient


@dataclass
class ConceptCandidates:
    slug: str
    segments: list[Segment]     # the concept's own candidates from, best first


def stretch_ref(segment: Segment) -> str:
    """Stable name of a stretch of one video: '<youtube_id>:<start>-<end>' in whole seconds."""
    return f"{segment.youtube_id}:{int(segment.start_s)}-{int(segment.end_s)}"


def _overlaps(a: Segment, b: Segment, min_seconds: float) -> bool:
    return a.youtube_id == b.youtube_id and min(a.end_s, b.end_s) - max(a.start_s, b.start_s) >= min_seconds


def _minutes(segment: Segment) -> float:
    return max((segment.end_s - segment.start_s) / 60, MIN_MINUTES)


def _shown(own: Segment, stretch: Segment, role: str) -> PathSegment:
    """What the learner sees for a concept: the stretch's time range, described and scored by the concept's own judgement."""
    data = own.model_dump(include=set(Segment.model_fields))        # a PathSegment passed in keeps only the plain segment fields
    data.update(start_s=stretch.start_s, end_s=stretch.end_s)
    return PathSegment(**data, ref=stretch_ref(stretch), role=role)  # type: ignore[arg-type]


def _follow_ups(candidates: list[Segment], primary: Segment, taken: set[str], limits: PathLimits) -> list[Segment]:
    """Own candidates from a different video than the primary, short enough, best first."""
    ordered = sorted(candidates, key=lambda s: (-s.score, s.end_s - s.start_s, s.youtube_id, s.start_s))
    picks = [s for s in ordered if s.youtube_id != primary.youtube_id and (s.end_s - s.start_s) / 60 <= limits.follow_up_max_minutes
             and stretch_ref(s) not in taken]
    return picks[:limits.follow_ups_per_concept]


def choose_segments(concepts: list[ConceptCandidates], limits: PathLimits | None = None) -> dict[str, list[PathSegment]]:
    """{slug: [primary, follow-ups...]} for one module; [] means a gap."""
    limits = limits or get_limits().path
    by_slug = {c.slug: sorted(c.segments, key=lambda s: (-s.score, s.youtube_id, s.start_s)) for c in concepts}
    pool = [(slug, seg) for slug in sorted(by_slug) for seg in by_slug[slug]]

    def covers(owner: str, seg: Segment) -> set[str]:
        return {owner} | {slug for slug, other in pool if slug != owner and _overlaps(seg, other, limits.min_overlap_seconds)}

    cover_of = [covers(owner, seg) for owner, seg in pool]
    uncovered = {slug for slug, segs in by_slug.items() if segs}
    selected: list[int] = []
    while uncovered:
        best_i, best_key = -1, None
        for i, (owner, seg) in enumerate(pool):
            gain = len(cover_of[i] & uncovered)
            if gain == 0 or i in selected:
                continue
            key = (gain * seg.score / _minutes(seg), seg.score)
            if best_key is None or key > best_key:
                best_i, best_key = i, key
        if best_i < 0:
            break
        selected.append(best_i)
        uncovered -= cover_of[best_i]

    result: dict[str, list[PathSegment]] = {slug: [] for slug in by_slug}
    for slug, own_segments in by_slug.items():
        options = []                                                   # (concept's own judgement, stretch that was chosen)
        for i in selected:
            if slug in cover_of[i]:
                stretch = pool[i][1]
                own = stretch if pool[i][0] == slug else next(s for s in own_segments if _overlaps(stretch, s, limits.min_overlap_seconds))
                options.append((own, stretch))
        if not options:
            continue
        own, stretch = min(options, key=lambda o: (-o[0].score, o[1].end_s - o[1].start_s, o[1].youtube_id, o[1].start_s))
        primary = _shown(own, stretch, "primary")
        follow = [_shown(s, s, "follow_up") for s in _follow_ups(own_segments, stretch, {primary.ref}, limits)]
        result[slug] = [primary, *follow]
    return refresh_sharing(result)


def refresh_sharing(chosen: dict[str, list[PathSegment]]) -> dict[str, list[PathSegment]]:
    """Fill `shared_with`: for each shown stretch, the OTHER concepts that show the same stretch."""
    users: dict[str, set[str]] = {}
    for slug, segments in chosen.items():
        for s in segments:
            users.setdefault(s.ref, set()).add(slug)
    return {slug: [s.model_copy(update={"shared_with": sorted(users[s.ref] - {slug})}) for s in segments] for slug, segments in chosen.items()}


def apply_veto(slug: str, chosen: list[PathSegment], candidates: list[Segment], ref: str, reason: str,
               limits: PathLimits | None = None) -> tuple[list[PathSegment], PathSegment | None]:
    """Remove the segment named `ref` from a concept's chosen list. Returns (new list, the vetoed segment with its reason), or
    (unchanged list, None) when `ref` is not one of the concept's segments. If the primary goes, the best remaining segment (a chosen
    one or an own candidate that does not overlap the vetoed stretch) becomes primary; with none left the concept is a gap."""
    limits = limits or get_limits().path
    target = next((s for s in chosen if s.ref == ref), None)
    if target is None:
        return chosen, None
    vetoed = target.model_copy(update={"veto_reason": reason})
    kept = [s for s in chosen if s.ref != ref]
    if target.role == "follow_up":
        return kept, vetoed
    pool: dict[str, Segment] = {s.ref: s for s in kept}
    for cand in candidates:
        if not _overlaps(cand, target, limits.min_overlap_seconds) and stretch_ref(cand) not in pool:
            pool[stretch_ref(cand)] = cand
    if not pool:
        return [], vetoed
    ordered = sorted(pool.values(), key=lambda s: (-s.score, s.end_s - s.start_s, s.youtube_id, s.start_s))
    primary = ordered[0]
    new_primary = _shown(primary, primary, "primary")
    taken = {new_primary.ref}
    follow = [_shown(s, s, "follow_up") for s in _follow_ups([c for c in ordered[1:]], primary, taken, limits)]
    return [new_primary, *follow], vetoed
