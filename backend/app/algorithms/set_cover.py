"""
set_cover.py - choose which segments a module's learner actually watches: pure functions, no network.

Why this file exists:
- The resolver gives every concept its own best 3 segments. Concepts of one module often share a stretch of the same video ("1:16-4:00 explains
  tokens AND how text becomes IDs"), and a learner should watch that once, not twice. Primaries are chosen score-first (see below); sharing is what the old greedy set cover was for:
 each concept's PRIMARY is its highest-scoring candidate; coverage per minute (how many concepts a
  stretch teaches per minute) is the LAST tie-break, after coverage and title similarity, among candidates within `path.score_tie_margin` (0.02).
- Only verdicts we already hold are used (by design): concept B counts as covered by a stretch when B has its own
  candidate segment in the same video overlapping it by at least `path.min_overlap_seconds`. No extra LLM calls.
- Each concept then gets one PRIMARY stretch (the best-scored chosen stretch that covers it, scored with that concept's own judgement) and
  up to `path.follow_ups_per_concept` FOLLOW-UPS: a short extra segment from a different video (at most `path.follow_up_max_minutes`).
- Before covering, nearby segments of ONE video for ONE concept are merged into one continuous watch range (`path.merge_gap_minutes`,
  default 3): the learner would otherwise skip back and forth over a few minutes. The merged range keeps the best component's score,
  coverage, clarity, depth and summary. A merge never crosses into a different concept's BEST segment (the gap between the two pieces must
  not overlap it), so a stretch that another concept relies on is never swallowed.
- A follow-up may come from the same video as the primary as long as it does not overlap the primary's range.
- A concept with no candidate gets an empty list: a gap slot (the gap filler handles it later).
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
    segments: list[Segment]     # the concept's own candidates from the resolver, best first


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
    """Own candidates short enough, not overlapping the primary stretch or each other, best first. The same video is fine."""
    ordered = sorted(candidates, key=lambda s: (-s.score, s.end_s - s.start_s, s.youtube_id, s.start_s))
    picks: list[Segment] = []
    for cand in ordered:
        if len(picks) == limits.follow_ups_per_concept:
            break
        if (cand.end_s - cand.start_s) / 60 > limits.follow_up_max_minutes or stretch_ref(cand) in taken:
            continue
        if any(_overlaps(cand, other, 1e-9) for other in [primary, *picks]):
            continue
        picks.append(cand)
    return picks


def _best_of(group: list[Segment]) -> Segment:
    return max(group, key=lambda g: (g.score, -g.start_s))


def merged_candidates(concepts: list[ConceptCandidates], limits: PathLimits | None = None) -> dict[str, list[Segment]]:
    """Each concept's candidates with nearby same-video pieces merged (see the module docstring). Best score first."""
    limits = limits or get_limits().path
    gap_limit = limits.merge_gap_minutes * 60
    bests = {c.slug: _best_of(c.segments) for c in concepts if c.segments}          # a concept's best segment is protected from merges
    result: dict[str, list[Segment]] = {}
    for concept in concepts:
        others = [b for slug, b in bests.items() if slug != concept.slug]
        out: list[Segment] = []
        for video in sorted({s.youtube_id for s in concept.segments}):
            pieces = sorted((s for s in concept.segments if s.youtube_id == video), key=lambda s: (s.start_s, s.end_s))
            group = [pieces[0]]
            for nxt in pieces[1:]:
                gap = nxt.start_s - max(g.end_s for g in group)
                gap_start = max(g.end_s for g in group)
                blocked = gap > 0 and any(o.youtube_id == video and min(o.end_s, nxt.start_s) - max(o.start_s, gap_start) > 0 for o in others)
                if gap <= gap_limit and not blocked:
                    group.append(nxt)
                else:
                    out.append(_combine(group))
                    group = [nxt]
            out.append(_combine(group))
        result[concept.slug] = sorted(out, key=lambda s: (-s.score, s.youtube_id, s.start_s))
    return result


def _combine(group: list[Segment]) -> Segment:
    if len(group) == 1:
        return group[0]
    best = _best_of(group)
    return best.model_copy(update={"start_s": min(g.start_s for g in group), "end_s": max(g.end_s for g in group),
                                   "low_confidence": any(g.low_confidence for g in group),
                                   "preferred_channel": any(g.preferred_channel for g in group)})


def _band(items: list[Segment], value, margin: float) -> list[Segment]:
    """Keep the items whose value is within `margin` of the best one (a tie band)."""
    top = max(value(i) for i in items)
    return [i for i in items if top - value(i) <= margin + 1e-9]


def choose_segments(concepts: list[ConceptCandidates], limits: PathLimits | None = None,
                    title_sim: dict[str, dict[str, float]] | None = None) -> dict[str, list[PathSegment]]:
    """{slug: [primary, follow-ups...]} for one module; [] means a gap.

    Primary = the concept's highest-scoring (merged) candidate. Candidates within `path.score_tie_margin` (0.02) of that score are TIED and
    are separated in this order: judge coverage, then how close the video's TITLE is to the concept
    (`title_sim[slug][youtube_id]`, so a dedicated video beats a short clip from a general one), then concepts taught per minute.
    Then concepts whose primaries overlap in one video are shown the same stretch (watch it once)."""
    limits = limits or get_limits().path
    by_slug = merged_candidates(concepts, limits)                      # nearby pieces of one video are one continuous range
    by_slug = {slug: sorted(segs, key=lambda s: (-s.score, s.youtube_id, s.start_s)) for slug, segs in by_slug.items()}
    pool = [(slug, seg) for slug in sorted(by_slug) for seg in by_slug[slug]]

    def teaches(owner: str, seg: Segment) -> int:
        return 1 + len({slug for slug, other in pool if slug != owner and _overlaps(seg, other, limits.min_overlap_seconds)})

    primaries: dict[str, Segment] = {}
    for slug, segs in by_slug.items():
        if not segs:
            continue
        near = [c for c in segs if segs[0].score - c.score <= limits.score_tie_margin + 1e-9]
        near = _band(near, lambda c: c.coverage, limits.coverage_tie_margin)
        sims = (title_sim or {}).get(slug, {})
        near = _band(near, lambda c: sims.get(c.youtube_id, 0.0), limits.title_tie_margin)
        primaries[slug] = max(near, key=lambda c: (teaches(slug, c) / _minutes(c), c.score, -c.start_s, c.youtube_id))

    result: dict[str, list[PathSegment]] = {slug: [] for slug in by_slug}
    fixed: list[Segment] = []                                          # stretches already shown to some concept, best-scoring first
    for slug in sorted(primaries, key=lambda sl: (-primaries[sl].score, sl)):
        own = primaries[slug]
        stretch = next((f for f in fixed if _overlaps(own, f, limits.min_overlap_seconds)), own)
        if stretch is own:
            fixed.append(own)
        primary = _shown(own, stretch, "primary")
        follow = [_shown(s, s, "follow_up") for s in _follow_ups(by_slug[slug], stretch, {primary.ref}, limits)]
        result[slug] = [primary, *follow]
    return refresh_sharing(result)


def shown_after_search(slug: str, stored: list[dict], chosen: list[dict], limits: PathLimits | None = None) -> list[dict] | None:
    """What a concept should show after a search for it alone ("Find a video"), or None to leave what it shows now.

    `stored` is what the search saved (`path_steps.segments`: video candidates, or articles and a note); `chosen` is what the screen shows now.
    A segment the educator vetoed stays vetoed, so a search cannot bring it back. No LLM call: the choice is the same code as the path builder's."""
    limits = limits or get_limits().path
    vetoed = [PathSegment.model_validate(i) for i in chosen if i.get("kind", "video") == "video" and i.get("veto_reason")]
    found = [Segment.model_validate({k: v for k, v in i.items() if k in Segment.model_fields}) for i in stored if i.get("kind", "video") == "video"]
    candidates = [c for c in found if not any(_overlaps(c, v, limits.min_overlap_seconds) for v in vetoed)]
    shown = choose_segments([ConceptCandidates(slug, candidates)], limits)[slug]
    fallback = [] if shown else [i for i in stored if i.get("kind") in ("article", "note")]
    if not shown and not fallback:
        return None
    return [s.model_dump() for s in [*shown, *vetoed]] + fallback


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
