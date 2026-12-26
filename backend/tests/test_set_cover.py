"""
test_set_cover.py - choosing segments across one module: greedy weighted set cover, shared stretches,
follow-ups, gaps, and what happens after an educator veto. Pure functions, hand-built segments, no network.
"""
from app.algorithms.set_cover import ConceptCandidates, apply_veto, choose_segments, merged_candidates, shown_after_search, stretch_ref
from app.limits import PathLimits
from app.schemas.mapping import Segment

LIM = PathLimits(follow_up_max_minutes=8, follow_ups_per_concept=1, merge_gap_minutes=3, score_tie_margin=0.05, min_overlap_seconds=30, max_vetoes_per_concept=1, why_next_max_chars=200)


def seg(video, start, end, score, summary="", depth="intro", coverage=2.5):
    return Segment(youtube_id=video, start_s=start, end_s=end, score=score, coverage=coverage, depth=depth, clarity=3.0, summary=summary or f"{video} teaches it")


def pick(concepts, limits=LIM, title_sim=None):
    return choose_segments([ConceptCandidates(slug, segs) for slug, segs in concepts], limits, title_sim)


def test_a_stretch_that_teaches_two_concepts_is_chosen_once_and_marked_shared():
    a1, a2 = seg("v1", 60, 240, 0.8, "A in v1"), seg("v2", 0, 120, 0.6)
    b1, b2 = seg("v1", 100, 260, 0.7, "B in v1"), seg("v3", 0, 600, 0.72)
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


def test_a_follow_up_may_come_from_the_same_video_if_it_does_not_overlap_the_primary():
    out = pick([("a", [seg("v1", 0, 100, 0.9), seg("v1", 900, 1000, 0.5)])])                # 13 minutes apart: not merged
    assert [(s.youtube_id, s.role, s.start_s) for s in out["a"]] == [("v1", "primary", 0), ("v1", "follow_up", 900)]


def test_the_follow_up_guard_rejects_anything_overlapping_the_primary_or_another_follow_up():
    from app.algorithms.set_cover import _follow_ups
    primary = seg("v1", 0, 300, 0.9)
    overlapping, clear_a, clear_b = seg("v1", 250, 400, 0.8), seg("v1", 1000, 1100, 0.7), seg("v1", 1050, 1150, 0.6)
    two = LIM.model_copy(update={"follow_ups_per_concept": 2})
    picks = _follow_ups([primary, overlapping, clear_a, clear_b], primary, set(), two)
    assert [(s.start_s) for s in picks] == [1000]                                              # 250 overlaps the primary; 1050 overlaps the first follow-up


# ---------------------------------------------------------------- merging nearby segments of one video for one concept

def merged(concepts, limits=LIM):
    return {slug: [(s.youtube_id, s.start_s, s.end_s, s.score) for s in segs]
            for slug, segs in merged_candidates([ConceptCandidates(slug, segs) for slug, segs in concepts], limits).items()}


def test_segments_within_the_gap_merge_into_one_range_and_keep_the_best_score_and_summary():
    best, weaker = seg("v1", 0, 120, 0.9, "the best one"), seg("v1", 240, 360, 0.6, "the weaker one")            # 2-minute gap
    out = merge = merged_candidates([ConceptCandidates("a", [weaker, best])], LIM)["a"]
    assert len(out) == 1 and (out[0].start_s, out[0].end_s, out[0].score, out[0].summary) == (0, 360, 0.9, "the best one")


def test_the_gap_limit_is_inclusive_and_comes_from_config():
    a, b = seg("v1", 0, 120, 0.9), seg("v1", 300, 400, 0.8)                                                      # exactly 3 minutes apart
    assert merged([("a", [a, b])])["a"] == [("v1", 0, 400, 0.9)]
    assert len(merged([("a", [a, b])], LIM.model_copy(update={"merge_gap_minutes": 2}))["a"]) == 2               # 3 min > 2 min
    assert len(merged([("a", [a, seg("v1", 121, 200, 0.7)])], LIM.model_copy(update={"merge_gap_minutes": 0}))["a"]) == 2
    assert len(merged([("a", [a, seg("v1", 100, 200, 0.7)])], LIM.model_copy(update={"merge_gap_minutes": 0}))["a"]) == 1   # overlapping still merge


def test_merging_chains_and_never_joins_different_videos():
    out = merged([("a", [seg("v1", 0, 100, 0.7), seg("v1", 200, 300, 0.9), seg("v1", 400, 500, 0.8), seg("v2", 150, 250, 0.95)])])["a"]
    assert sorted(out) == [("v1", 0, 500, 0.9), ("v2", 150, 250, 0.95)]


def test_merging_never_crosses_into_another_concepts_best_segment():
    a1, a2 = seg("v1", 0, 100, 0.9), seg("v1", 250, 350, 0.8)                                  # the gap is 100-250
    b_best = seg("v1", 150, 200, 0.9)                                                          # B's BEST segment sits inside A's gap
    assert merged([("a", [a1, a2]), ("b", [b_best])])["a"] == [("v1", 0, 100, 0.9), ("v1", 250, 350, 0.8)]
    out = pick([("a", [a1, a2]), ("b", [b_best])])
    assert all(s.start_s != 0 or s.end_s != 350 for s in out["a"])                              # no 0-350 range anywhere in A's path


def test_only_the_other_concepts_best_segment_blocks_a_merge_not_its_weaker_ones():
    a1, a2 = seg("v1", 0, 100, 0.9), seg("v1", 250, 350, 0.8)
    b_best, b_weak = seg("v2", 0, 100, 0.9), seg("v1", 150, 200, 0.5)                          # B's weaker candidate sits in A's gap
    assert merged([("a", [a1, a2]), ("b", [b_best, b_weak])])["a"] == [("v1", 0, 350, 0.9)]


def test_a_shared_stretch_at_the_edge_of_a_segment_does_not_block_merging():
    a1, a2 = seg("v1", 0, 100, 0.9), seg("v1", 200, 300, 0.8)
    b_best = seg("v1", 50, 100, 0.9)                                                           # overlaps A's own segment, not the gap
    assert merged([("a", [a1, a2]), ("b", [b_best])])["a"] == [("v1", 0, 300, 0.9)]


def test_the_merged_range_is_what_the_path_shows_and_the_score_is_the_judges_best():
    out = pick([("a", [seg("v1", 0, 120, 0.9, "first"), seg("v1", 200, 320, 0.7, "second")])])
    assert len(out["a"]) == 1 and out["a"][0].ref == "v1:0-320" and (out["a"][0].start_s, out["a"][0].end_s) == (0, 320)
    assert out["a"][0].score == 0.9 and out["a"][0].summary == "first"


def test_short_overlap_does_not_merge_concepts():
    out = pick([("a", [seg("v1", 0, 100, 0.8)]), ("b", [seg("v1", 90, 200, 0.8)])])        # 10 s overlap < 30 s
    assert out["a"][0].shared_with == [] and out["b"][0].shared_with == [] and out["a"][0].ref != out["b"][0].ref


def test_a_concept_without_candidates_is_a_gap_and_does_not_break_the_others():
    out = pick([("a", [seg("v1", 0, 100, 0.8)]), ("c", [])])
    assert out["c"] == [] and out["a"][0].role == "primary"


# ---------------------------------------------------------------- primary choice: highest judge score first

def test_the_highest_scoring_candidate_is_the_primary_even_if_it_is_much_longer():
    out = pick([("a", [seg("v1", 0, 60, 0.60), seg("v2", 0, 600, 0.90)])])               # 1 min at 0.60 vs 10 min at 0.90
    assert out["a"][0].youtube_id == "v2" and out["a"][0].score == 0.90


def test_within_the_tie_margin_the_candidate_covering_more_per_minute_wins():
    out = pick([("a", [seg("v1", 0, 600, 0.90), seg("v2", 0, 120, 0.86)])])              # 0.04 apart: efficiency decides -> the 2-minute one
    assert out["a"][0].youtube_id == "v2"
    out = pick([("a", [seg("v1", 0, 600, 0.90), seg("v2", 0, 120, 0.84)])])              # 0.06 apart: score decides
    assert out["a"][0].youtube_id == "v1"


def test_the_tie_margin_is_inclusive_and_comes_from_config():
    pair = [("a", [seg("v1", 0, 600, 0.90), seg("v2", 0, 120, 0.85)])]
    assert pick(pair)["a"][0].youtube_id == "v2"                                          # exactly 0.05 apart counts as a tie
    assert pick(pair, LIM.model_copy(update={"score_tie_margin": 0.0}))["a"][0].youtube_id == "v1"


def test_among_equals_a_stretch_that_teaches_two_concepts_beats_one_that_teaches_one():
    shared, alone = seg("v1", 0, 180, 0.80), seg("v2", 0, 180, 0.80)
    out = pick([("a", [alone, shared]), ("b", [seg("v1", 30, 150, 0.70)])])
    assert out["a"][0].youtube_id == "v1" and out["a"][0].shared_with == ["b"] and out["b"][0].ref == out["a"][0].ref


def test_a_concept_does_not_give_up_a_clearly_better_segment_just_to_share():
    out = pick([("a", [seg("v1", 0, 180, 0.90)]), ("b", [seg("v1", 30, 150, 0.60), seg("v3", 0, 300, 0.90)])])
    assert out["b"][0].youtube_id == "v3" and out["a"][0].shared_with == [] and out["b"][0].shared_with == []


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


# ---------------------------------------------------------------- tie rule of 20 Dec: margin 0.02; coverage, then title similarity, then per minute

LIM02 = LIM.model_copy(update={"score_tie_margin": 0.02})


def test_ibm_clip_vs_the_dedicated_tokenizer_video_the_dedicated_video_wins_the_tie():
    ibm, karpathy = seg("ibm", 76, 165, 0.90), seg("karpathy", 0, 243, 0.89)                 # the live case: 1.5 min clip vs 4 min dedicated video
    assert pick([("tokens", [ibm, karpathy])], LIM.model_copy(update={"score_tie_margin": 0.05}))["tokens"][0].youtube_id == "ibm"   # the OLD rule: per-minute
    out = pick([("tokens", [ibm, karpathy])], LIM02, {"tokens": {"ibm": 0.41, "karpathy": 0.78}})
    assert out["tokens"][0].youtube_id == "karpathy" and out["tokens"][1].youtube_id == "ibm"          # same coverage: the title closest to the concept wins


def test_coverage_decides_before_title_similarity():
    ibm, karpathy = seg("ibm", 76, 165, 0.90, coverage=3.0), seg("karpathy", 0, 243, 0.89, coverage=2.0)
    out = pick([("tokens", [ibm, karpathy])], LIM02, {"tokens": {"ibm": 0.41, "karpathy": 0.78}})
    assert out["tokens"][0].youtube_id == "ibm"                                                         # clearly better coverage beats the better title


def test_coverage_within_a_quarter_point_counts_as_equal():
    a, b = seg("a", 0, 100, 0.90, coverage=2.6), seg("b", 0, 300, 0.90, coverage=2.4)
    assert pick([("c", [a, b])], LIM02, {"c": {"a": 0.4, "b": 0.7}})["c"][0].youtube_id == "b"
    far = seg("a", 0, 100, 0.90, coverage=3.0)
    assert pick([("c", [far, b])], LIM02, {"c": {"a": 0.4, "b": 0.7}})["c"][0].youtube_id == "a"


def test_per_minute_only_decides_when_coverage_and_title_are_tied():
    short, long = seg("s", 0, 90, 0.90), seg("l", 0, 400, 0.90)
    assert pick([("c", [long, short])], LIM02, {"c": {"s": 0.5, "l": 0.52}})["c"][0].youtube_id == "s"   # titles within 0.05: efficiency
    assert pick([("c", [long, short])], LIM02)["c"][0].youtube_id == "s"                                  # no title information at all: efficiency


def test_a_score_gap_wider_than_the_new_margin_is_not_a_tie_even_if_the_title_is_better():
    best, other = seg("best", 0, 400, 0.90), seg("other", 0, 100, 0.87)                                  # 0.03 apart: the old 0.05 margin would call it a tie
    assert pick([("c", [best, other])], LIM02, {"c": {"best": 0.3, "other": 0.9}})["c"][0].youtube_id == "best"


def test_the_margins_come_from_the_limits_file():
    from app.limits import get_limits
    lim = get_limits().path
    assert lim.score_tie_margin == 0.02 and lim.coverage_tie_margin == 0.25 and lim.title_tie_margin == 0.05


# ---------- after a search for one concept ----------

def _stored(youtube_id: str = "v1", start: int = 0, end: int = 200, **extra) -> dict:
    return {"youtube_id": youtube_id, "start_s": start, "end_s": end, "score": 0.9, "coverage": 3, "depth": "intro", "clarity": 3,
            "summary": "s", **extra}


ARTICLE = {"kind": "article", "title": "Page", "url": "https://example.org/a", "summary": "Ours."}


def test_a_found_video_replaces_the_article_that_was_shown():
    shown = shown_after_search("c", [_stored()], [ARTICLE])
    assert [(i["youtube_id"], i["role"], i["ref"]) for i in shown] == [("v1", "primary", "v1:0-200")]


def test_found_articles_are_shown_as_they_are():
    assert shown_after_search("c", [ARTICLE], []) == [ARTICLE]


def test_a_search_that_saved_nothing_changes_nothing():
    assert shown_after_search("c", [], [ARTICLE]) is None


def test_a_vetoed_segment_is_not_brought_back_by_a_search():
    vetoed = _stored(veto_reason="wrong topic", ref="v1:0-200")
    assert shown_after_search("c", [_stored()], [vetoed]) is None
    shown = shown_after_search("c", [_stored(), _stored("v2")], [vetoed])
    assert [(i["youtube_id"], i["veto_reason"]) for i in shown] == [("v2", ""), ("v1", "wrong topic")]
