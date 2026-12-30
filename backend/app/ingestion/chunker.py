"""Ingestion helpers for chunker."""
import re

from app.limits import ChunkingLimits, get_limits
from app.schemas.resources import Chunk, TranscriptSegment

_SENTENCE_END = re.compile(r"""[.?!…]["')\]]*\s*$""")
_SOUND_TAG = re.compile(r"^\s*[\[(][^\])]{1,40}[\])]\s*$")     # Match transcript stage directions such as “[Music]”.
_SPACES = re.compile(r"\s+")


def clean_segments(segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    out = []
    for seg in sorted(segments, key=lambda s: (s.start_s, s.end_s)):
        text = _SPACES.sub(" ", seg.text).strip()
        if text and not _SOUND_TAG.match(text):
            out.append(TranscriptSegment(text=text, start_s=seg.start_s, end_s=seg.end_s))
    return out


def chunk_transcript(segments: list[TranscriptSegment], limits: ChunkingLimits | None = None) -> list[Chunk]:
    lim = limits or get_limits().chunking
    segs = clean_segments(segments)
    n = len(segs)
    chunks: list[Chunk] = []
    i = 0
    while i < n:
        start = segs[i].start_s
        k, last_sentence = i, None
        while k < n and segs[k].end_s - start <= lim.max_seconds:
            if segs[k].end_s - start >= lim.min_seconds and _SENTENCE_END.search(segs[k].text):
                last_sentence = k
            k += 1
        if k == i:                                      # Keep a long caption line intact.
            j = i
        elif k == n:
            j = n - 1
        else:
            j = last_sentence if last_sentence is not None else k - 1
        chunks.append(Chunk(start_s=start, end_s=segs[j].end_s, text=" ".join(s.text for s in segs[i:j + 1])))
        if j == n - 1:
            break
        # Preserve overlap by backing up to the window boundary.
        nxt = j + 1
        while nxt - 1 > i and segs[nxt - 1].start_s >= segs[j].end_s - lim.overlap_seconds:
            nxt -= 1
        i = max(nxt, i + 1)                             # Ensure the next chunk starts after the current one.
    return chunks
