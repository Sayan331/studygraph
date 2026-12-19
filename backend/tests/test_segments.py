"""
test_segments.py - merging judged chunks and the score formula (pure; no network).
"""
import pytest

from app.algorithms.scoring import depth_match, score_segment
from app.algorithms.segments import JudgedChunk, merge_and_score
from app.limits import get_limits
from app.schemas.mapping import ChunkVerdict


def jc(vid, start, end, coverage=3, depth="working", clarity=3, preferred=False, summary="s", low=False):
    return JudgedChunk(vid, start, end, ChunkVerdict(ref="", coverage=coverage, depth=depth, clarity=clarity, summary=summary), preferred, low)


def test_adjacent_and_overlapping_good_chunks_merge_into_one_segment():
    segs = merge_and_score([jc("a", 0, 70), jc("a", 55, 125), jc("a", 125, 190)], "core")
    assert len(segs) == 1 and (segs[0].start_s, segs[0].end_s) == (0, 190)


def test_a_real_gap_or_another_video_makes_a_new_segment():
    segs = merge_and_score([jc("a", 0, 70), jc("a", 300, 370), jc("b", 0, 70)], "core")
    assert len(segs) == 3


def test_weak_chunks_are_not_part_of_any_segment():
    assert merge_and_score([jc("a", 0, 70, coverage=1), jc("a", 70, 140, coverage=0)], "core") == []
    segs = merge_and_score([jc("a", 0, 70, coverage=3), jc("a", 70, 140, coverage=1), jc("a", 140, 210, coverage=3)], "core")
    assert [(s.start_s, s.end_s) for s in segs] == [(0, 70), (140, 210)]       # the weak chunk splits the stretch


def test_best_segment_comes_first_and_at_most_three_are_returned():
    chunks = [jc(f"v{i}", 0, 70, coverage=2 + (i % 2), clarity=1 + (i % 3)) for i in range(6)]
    segs = merge_and_score(chunks, "core")
    assert len(segs) == 3 and [s.score for s in segs] == sorted((s.score for s in segs), reverse=True)


def test_depth_match_table():
    assert depth_match("intro", "foundation") == 1 and depth_match("working", "foundation") == 0.5 and depth_match("interview", "foundation") == 0


def test_score_formula_with_shipped_weights():
    w = get_limits().scoring
    perfect = score_segment(3, "working", 3, True, "core", 120)
    assert perfect == pytest.approx(w.coverage + w.depth_match + w.clarity + w.preferred_channel)
    assert score_segment(3, "working", 3, False, "core", 120) == pytest.approx(perfect - w.preferred_channel)
    assert score_segment(0, "interview", 1, False, "foundation", 120) == pytest.approx(w.clarity / 3, abs=1e-3)


def test_long_segments_are_penalised_but_capped():
    base = score_segment(3, "working", 3, False, "core", 25 * 60)
    assert score_segment(3, "working", 3, False, "core", 35 * 60) == pytest.approx(base - 0.10)
    assert score_segment(3, "working", 3, False, "core", 300 * 60) == pytest.approx(base - 0.20)


def test_preferred_channel_and_matching_depth_raise_the_ranking():
    segs = merge_and_score([jc("plain", 0, 70, depth="intro"), jc("fav", 0, 70, depth="working", preferred=True)], "core")
    assert segs[0].youtube_id == "fav" and segs[0].preferred_channel


def test_segment_summary_comes_from_the_best_chunk_and_low_confidence_propagates():
    segs = merge_and_score([jc("a", 0, 70, coverage=2, summary="ok"), jc("a", 70, 140, coverage=3, summary="best", low=True)], "core")
    assert segs[0].summary == "best" and segs[0].low_confidence


def test_no_field_can_carry_transcript_text():
    assert "text" not in merge_and_score([jc("a", 0, 70)], "core")[0].model_dump()
