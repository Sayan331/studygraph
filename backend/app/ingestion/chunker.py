"""
chunker.py - cuts a timed transcript into 60-90 second chunks with 15 seconds of overlap.

Why this file exists:
- Searching a whole transcript is useless ("where in this 2-hour video is chunking explained?"), and single caption
  lines are too short to carry meaning. Chunks of about a minute are what we embed and what the segment mapper
  retrieves; every chunk keeps its start and end time, because the timestamp is the product.
- Pure function, no network and no database: easy to test on its own.

How it cuts (all sizes come from config/limits.yaml):
1. Starting at a caption line, take as many following lines as fit in `max_seconds`.
2. Cut at the LAST sentence end (. ? ! ...) that makes the chunk at least `min_seconds` long. YouTube's automatic
   captions often have no punctuation at all; then cut at the last line boundary that fits.
3. The next chunk starts about `overlap_seconds` before the cut (at a line boundary), so an explanation that
   straddles a cut appears whole in at least one chunk.
4. A single caption line longer than `max_seconds` becomes a chunk on its own (never split mid-line).
Guarantees (tested): chunks are in time order, none longer than `max_seconds` (except the single-line case above),
no caption line is lost, and consecutive chunks never leave a gap.
"""
import re

from app.limits import ChunkingLimits, get_limits
from app.schemas.resources import Chunk, TranscriptSegment

_SENTENCE_END = re.compile(r"""[.?!…]["')\]]*\s*$""")
_SOUND_TAG = re.compile(r"^\s*[\[(][^\])]{1,40}[\])]\s*$")     # "[Music]", "(applause)"
_SPACES = re.compile(r"\s+")


def clean_segments(segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    """Tidy whitespace, drop empty lines and bare sound tags like [Music], keep time order."""
    out = []
    for seg in sorted(segments, key=lambda s: (s.start_s, s.end_s)):
        text = _SPACES.sub(" ", seg.text).strip()
        if text and not _SOUND_TAG.match(text):
            out.append(TranscriptSegment(text=text, start_s=seg.start_s, end_s=seg.end_s))
    return out


def chunk_transcript(segments: list[TranscriptSegment], limits: ChunkingLimits | None = None) -> list[Chunk]:
    """Cut a transcript into overlapping chunks (see the module docstring for the rules)."""
    lim = limits or get_limits().chunking
    segs = clean_segments(segments)
    n = len(segs)
    chunks: list[Chunk] = []
    i = 0
    while i < n:
        start = segs[i].start_s
        k, last_sentence = i, None                      # k walks over the lines that still fit
        while k < n and segs[k].end_s - start <= lim.max_seconds:
            if segs[k].end_s - start >= lim.min_seconds and _SENTENCE_END.search(segs[k].text):
                last_sentence = k
            k += 1
        if k == i:                                      # one line alone is longer than max_seconds
            j = i
        elif k == n:                                    # everything that is left fits
            j = n - 1
        else:
            j = last_sentence if last_sentence is not None else k - 1
        chunks.append(Chunk(start_s=start, end_s=segs[j].end_s, text=" ".join(s.text for s in segs[i:j + 1])))
        if j == n - 1:
            break
        # Next chunk: walk back from the line after the cut while lines still start within the overlap window.
        nxt = j + 1
        while nxt - 1 > i and segs[nxt - 1].start_s >= segs[j].end_s - lim.overlap_seconds:
            nxt -= 1
        i = max(nxt, i + 1)                             # always move forward
    return chunks
