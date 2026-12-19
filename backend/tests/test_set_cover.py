"""
test_set_cover.py - choosing segments across one module: greedy weighted set cover, shared stretches,
follow-ups, gaps, and what happens after an educator veto. Pure functions, hand-built segments, no network.
"""
from app.algorithms.set_cover import ConceptCandidates, apply_veto, choose_segments, stretch_ref
from app.limits import PathLimits
from app.schemas.mapping import Segment

LIM = PathLimits(follow_up_max_minutes=8, follow_ups_per_concept=1, min_overlap_seconds=30, max_vetoes_per_concept=1, why_next_max_chars=200)


def seg(video, start, end, score, summary="", depth="intro"):
    return Segment(youtube_id=video, start_s=start, end_s=end, score=score, coverage=2.5, depth=depth, clarity=3.0, summary=summary or f"{video} teaches it")


def pick(concepts, limits=LIM):
    return choose_segments([ConceptCandidates(slug, segs) for slug, segs in concepts], limits)


def test_a_stretch_that_teaches_two_concepts_is_chosen_once_and_marked_shared():
    a1, a2 = seg("v1", 60, 240, 0.8, "A in v1"), seg("v2", 0, 120, 0.6)
    b1, b2 = seg("v1", 100, 260, 0.7, "B in v1"), seg("v3", 0, 600, 0.9)
    out = pick([("a", [a1, a2]), ("b", [b2, b1])])
    assert [s.role for s in out["a"]] == ["primary", "follow_up"] and out["a"][0].ref == stretch_ref(a1)
    assert out["a"][0].shared_with == ["b"]
    primary_b = out["b"][0]
    assert primary_b.ref == out["a"][0].ref and primary_b.shared_with == ["a"]       # the same stretch: watch it once
    assert primary_b.summary == "B in v1" and primary_b.score == 0.7                 # ...described and scored for B, not for A
    assert (primary_b.start_s, primary_b.end_s) == (60, 240)


def test_follow_up_is_a_different_video_within_the_minute_limit_and_not_more_than_allowed():
    a1, long_other, short_other, third = seg("v1", 0, 120, 0.9), seg("v2", 0, 900, 0.7), seg("v3", 0, 300, 0.6), seg("v4", 0, 100, 0.5)
    out = pick([("a", [a1, long_other, short_other, third])])
    assert [(s.youtube_id, s.role) for s in out["a"]] == [("v1", "primary"), ("v3", "follow_up")]    # v2 is 15 min: too long; only 1 follow-up
    out = pick([("a", [a1, long_other, short_other, third])], LIM.model_copy(update={"follow_ups_per_concept": 0}))
    assert [s.role for s in out["a"]] == ["primary"]
    out = pick([("a", [a1, long_other, short_other, third])], LIM.model_copy(update={"follow_up_max_minutes": 20}))
    assert out["a"][1].youtube_id == "v2"                                                              # the minute limit comes from config


def test_a_follow_up_never_comes_from_the_primary_video():
    out = pick([("a", [seg("v1", 0, 120, 0.9), seg("v1", 600, 700, 0.8)])])
    assert len(out["a"]) == 1


def test_short_overlap_does_not_merge_concepts():
    out = pick([("a", [seg("v1", 0, 100, 0.8)]), ("b", [seg("v1", 90, 200, 0.8)])])        # 10 s overlap < 30 s
    assert out["a"][0].shared_with == [] and out["b"][0].shared_with == [] and out["a"][0].ref != out["b"][0].ref


def test_a_concept_without_candidates_is_a_gap_and_does_not_break_the_others():
    out = pick([("a", [seg("v1", 0, 100, 0.8)]), ("c", [])])
    assert out["c"] == [] and out["a"][0].role == "primary"


def test_greedy_takes_the_efficient_short_stretch_first_and_the_long_shared_one_only_where_needed():
    # a: 4-min shared stretch (also teaches b) or a 1-min own stretch. 1-min: 0.8/1 = 0.8 per minute beats 2 x 0.8 / 4 = 0.4.
    out = pick([("a", [seg("v1", 0, 240, 0.8), seg("v2", 0, 60, 0.8)]), ("b", [seg("v1", 0, 240, 0.8)])])
    assert out["a"][0].youtube_id == "v2"                                             # a's primary: the short one
    assert out["b"][0].youtube_id == "v1" and [s.role for s in out["b"]] == ["primary"]   # b still gets its stretch
    assert out["a"][1].role == "follow_up" and out["a"][1].ref == out["b"][0].ref        # and a may watch the long one as a follow-up
    assert out["b"][0].shared_with == ["a"]


def test_choice_is_deterministic_and_independent_of_input_order():
    data = [("a", [seg("v1", 0, 120, 0.8), seg("v2", 0, 120, 0.8)]), ("b", [seg("v1", 0, 120, 0.8), seg("v2", 0, 120, 0.8)])]
    assert pick(data) == pick(list(reversed(data)))


def test_apply_veto_promotes_the_next_best_candidate_and_stores_the_reason():
    a1, a2, a3 = seg("v1", 0, 120, 0.9), seg("v2", 0, 100, 0.7), seg("v3", 0, 100, 0.5)
    chosen = pick([("a", [a1, a2, a3])])["a"]                                         # primary v1, follow-up v2
    new, vetoed = apply_veto("a", chosen, [a1, a2, a3], chosen[0].ref, "off topic", LIM)
    assert vetoed.veto_reason == "off topic" and vetoed.ref == chosen[0].ref
    assert [(s.youtube_id, s.role) for s in new] == [("v2", "primary"), ("v3", "follow_up")]
    assert all(s.ref != vetoed.ref for s in new)


def test_vetoing_the_only_segment_makes_a_gap():
    a1 = seg("v1", 0, 120, 0.9)
    chosen = pick([("a", [a1])])["a"]
    new, vetoed = apply_veto("a", chosen, [a1], chosen[0].ref, "wrong concept", LIM)
    assert new == [] and vetoed is not None


def test_vetoing_a_follow_up_just_drops_it_and_an_unknown_ref_changes_nothing():
    a1, a2 = seg("v1", 0, 120, 0.9), seg("v2", 0, 100, 0.7)
    chosen = pick([("a", [a1, a2])])["a"]
    new, vetoed = apply_veto("a", chosen, [a1, a2], chosen[1].ref, "repeats the first", LIM)
    assert [s.youtube_id for s in new] == ["v1"] and vetoed.role == "follow_up"
    same, none = apply_veto("a", chosen, [a1, a2], "nope:0-1", "x", LIM)
    assert same == chosen and none is None
