"""
test_chunker.py - the chunker's guarantees, on hand-made and random transcripts (no network, no model).

Why: chunk boundaries decide what retrieval can find. A lost caption line or a gap would make part of a video
unsearchable; an over-long chunk would blur the embedding.
"""
import random

import pytest

from app.ingestion.chunker import chunk_transcript, clean_segments
from app.limits import ChunkingLimits
from app.schemas.resources import TranscriptSegment

LIM = ChunkingLimits(min_seconds=60, max_seconds=90, overlap_seconds=15)


def seg(text, start, dur=4.0):
    return TranscriptSegment(text=text, start_s=start, end_s=start + dur)


def lecture(minutes=10, punctuated=True, step=4.0):
    """Caption lines of `step` seconds; every 4th line ends a sentence if punctuated."""
    out, t, i = [], 0.0, 0
    while t < minutes * 60:
        end = punctuated and i % 4 == 3
        out.append(seg(f"line {i} about retrieval{'.' if end else ''}", t, step))
        t, i = t + step, i + 1
    return out


def check_guarantees(segments, chunks, lim=LIM):
    cleaned = clean_segments(segments)
    assert chunks, "a non-empty transcript must give chunks"
    starts = [c.start_s for c in chunks]
    assert starts == sorted(starts) and len(set(starts)) == len(starts), "strictly increasing starts"
    for c in chunks:
        biggest_single = max((s.end_s - s.start_s for s in cleaned if s.start_s >= c.start_s and s.end_s <= c.end_s), default=0)
        assert c.end_s - c.start_s <= max(lim.max_seconds, biggest_single) + 1e-9
        assert c.text.strip()
    # no gaps: each chunk starts at or before the previous chunk's end
    for a, b in zip(chunks, chunks[1:]):
        assert b.start_s <= a.end_s + 1e-9
    # no lost lines: every cleaned line lies inside at least one chunk's time span and text
    for s in cleaned:
        assert any(c.start_s <= s.start_s + 1e-9 and s.end_s <= c.end_s + 1e-9 and s.text in c.text for c in chunks), s


def test_punctuated_lecture_cuts_at_sentence_ends_in_the_window():
    segments = lecture(10)
    chunks = chunk_transcript(segments, LIM)
    check_guarantees(segments, chunks)
    for c in chunks[:-1]:
        assert 60 <= c.end_s - c.start_s <= 90
        assert c.text.endswith("."), "cut at a sentence end"
    assert chunks[0].start_s == 0 and chunks[-1].end_s == 600


def test_consecutive_chunks_overlap_by_about_fifteen_seconds():
    chunks = chunk_transcript(lecture(10), LIM)
    for a, b in zip(chunks, chunks[1:]):
        overlap = a.end_s - b.start_s
        assert 0 <= overlap <= 15 + 4          # the overlap window plus at most one caption line


def test_automatic_captions_without_punctuation_still_chunk():
    segments = lecture(10, punctuated=False)
    chunks = chunk_transcript(segments, LIM)
    check_guarantees(segments, chunks)
    assert all(c.end_s - c.start_s <= 90 for c in chunks)
    assert max(c.end_s - c.start_s for c in chunks) >= 84         # fills the window, does not cut early


def test_short_transcript_is_one_chunk_and_empty_is_none():
    chunks = chunk_transcript([seg("hello.", 0), seg("world.", 4)], LIM)
    assert len(chunks) == 1 and chunks[0].text == "hello. world."
    assert chunk_transcript([], LIM) == []
    assert chunk_transcript([seg("[Music]", 0), seg("   ", 4)], LIM) == []


def test_a_caption_line_longer_than_the_maximum_stays_whole():
    segments = [seg("intro.", 0, 5), seg("a very long unbroken passage", 5, 200), seg("outro.", 205, 5)]
    chunks = chunk_transcript(segments, LIM)
    assert any(c.start_s == 5 and c.end_s == 205 for c in chunks)
    check_guarantees(segments, chunks)


def test_clean_segments_drops_sound_tags_and_fixes_whitespace_and_order():
    got = clean_segments([seg("  second   line ", 4), seg("[Music]", 2), seg("first", 0), seg("(applause)", 8), seg("", 9)])
    assert [s.text for s in got] == ["first", "second line"]


def test_same_input_same_output():
    segments = lecture(7)
    assert chunk_transcript(segments, LIM) == chunk_transcript(segments, LIM)


@pytest.mark.parametrize("seed", range(40))
def test_random_transcripts_keep_every_guarantee(seed):
    rng = random.Random(seed)
    t, segments = 0.0, []
    for i in range(rng.randint(1, 600)):
        dur = rng.choice([1.5, 2.0, 3.0, 4.0, 6.0, 12.0])
        gap = rng.choice([0.0, 0.0, 0.2, 1.0])
        text = f"word{i} " * rng.randint(1, 8) + rng.choice(["", "", ".", "?", "!"])
        segments.append(seg(text, t, dur))
        t += dur + gap
    check_guarantees(segments, chunk_transcript(segments, LIM))


def test_uses_the_shipped_limits_by_default():
    chunks = chunk_transcript(lecture(10))
    assert all(c.end_s - c.start_s <= 90 for c in chunks)
