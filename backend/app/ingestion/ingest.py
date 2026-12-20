"""
ingest.py - turns the chosen videos into stored, searchable chunks, paying for a transcript only when needed.

Why this file exists:
- After the funnel picks the videos worth a credit, each one must become: transcript -> chunks -> vectors ->
  saved. This module is that pipeline for a list of videos and it enforces the cache rules:
  * already saved (cache hit) or known to have no transcript (negative cache) -> the provider is NOT called;
  * the provider has no transcript but chapters exist -> use the chapter titles as a thin, low-confidence transcript (no credit);
  * otherwise ask the provider once, no retries.
- YouTube's caption flag is NOT used to decide anything here: it is only a hint for ranking. A video the funnel chose is
  fetched; if the provider really has nothing, chapters (if any) become a low-confidence fallback, otherwise the negative cache is written.
- It stops early, without losing finished work, when the budget is used up, the provider is rate limited, or two
  fetches fail in a row (a wrong key would otherwise burn through every video). The caller reports `stopped`.
- The store is an interface (`VideoStore`): `DbStore` for production, `MemoryStore` for tests.

Things a beginner may find surprising:
- A fetched transcript is saved RAW the moment it arrives (own transaction), before chunking, embedding or judging: if any later step
  fails, the next run finishes the video from the saved segments and no credit is spent twice.
- Each video is saved in its own transaction, so a crash on video 4 keeps videos 1-3 (and a retry skips them).
"""
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.db import resources_repo as rr
from app.ingestion.chunker import chunk_transcript
from app.ingestion.embedder import Embedder
from app.ingestion.ledger import BudgetExceeded
from app.ingestion.transcripts import NoTranscript, ProviderBusy, ProviderFailed, TranscriptProvider
from app.schemas.resources import Chunk, TranscriptSegment, VideoMeta

MAX_CONSECUTIVE_FAILURES = 2


class VideoStore(Protocol):
    async def states(self, youtube_ids: list[str]) -> dict[str, rr.State]: ...
    async def save(self, video: VideoMeta, segments: list[TranscriptSegment], chunks: list[Chunk], vectors: list[list[float]], source: str) -> None: ...
    async def save_none(self, video: VideoMeta) -> None: ...
    async def save_raw(self, video: VideoMeta, segments: list[TranscriptSegment], source: str) -> None: ...
    async def load_raw(self, youtube_id: str) -> list[TranscriptSegment] | None: ...


class DbStore:
    def __init__(self, session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]]) -> None:
        self.session_factory = session_factory

    async def states(self, youtube_ids: list[str]) -> dict[str, rr.State]:
        async with self.session_factory() as session:
            return await rr.video_states(session, youtube_ids)

    async def save(self, video, segments, chunks, vectors, source) -> None:
        async with self.session_factory() as session, session.begin():
            resource_id = await rr.upsert_video(session, video)
            await rr.save_transcript(session, resource_id, segments, chunks, vectors, source)

    async def save_raw(self, video, segments, source) -> None:
        async with self.session_factory() as session, session.begin():          # committed on its own, before anything else runs
            await rr.save_raw(session, await rr.upsert_video(session, video), segments, source)

    async def load_raw(self, youtube_id):
        async with self.session_factory() as session:
            return await rr.load_raw(session, youtube_id)

    async def save_none(self, video) -> None:
        async with self.session_factory() as session, session.begin():
            await rr.mark_no_transcript(session, await rr.upsert_video(session, video))


class MemoryStore:
    """Same behaviour in a dict, for tests."""

    def __init__(self, states: dict[str, rr.State] | None = None) -> None:
        self.state = dict(states or {})
        self.saved: dict[str, dict] = {}
        self.raw: dict[str, list[TranscriptSegment]] = {}

    async def states(self, youtube_ids):
        return {v: self.state.get(v, "unfetched") for v in youtube_ids}

    async def save(self, video, segments, chunks, vectors, source) -> None:
        self.state[video.youtube_id] = "transcript"
        self.saved[video.youtube_id] = {"segments": segments, "chunks": chunks, "vectors": vectors, "source": source}

    async def save_raw(self, video, segments, source) -> None:
        self.raw[video.youtube_id] = segments
        if self.state.get(video.youtube_id) != "transcript":
            self.state[video.youtube_id] = "raw"

    async def load_raw(self, youtube_id):
        return self.raw.get(youtube_id)

    async def save_none(self, video) -> None:
        self.state[video.youtube_id] = "none"


@dataclass
class IngestStats:
    videos_considered: int = 0
    cache_hits: int = 0                    # already saved with a transcript
    raw_recovered: int = 0                 # paid for earlier, saved raw, finished now WITHOUT a provider call
    known_without_transcript: int = 0      # negative cache: asked before, nothing there
    transcripts_fetched: int = 0           # provider calls that returned a transcript
    provider_calls: int = 0
    no_transcript: int = 0                 # provider said there are no captions (now remembered)
    chapters_fallback: int = 0             # low-confidence videos built from chapter titles
    failed: int = 0
    stopped: str | None = None             # 'budget', 'busy', 'failures' or None
    ready: list[str] = field(default_factory=list)            # youtube ids that now have chunks
    low_confidence: list[str] = field(default_factory=list)   # subset of `ready` built from chapters only


def chapters_as_segments(video: VideoMeta) -> list[TranscriptSegment]:
    """Thin stand-in transcript: one line per chapter, spanning from its start to the next chapter's start."""
    out = []
    for i, chapter in enumerate(video.chapters):
        end = video.chapters[i + 1].start_s if i + 1 < len(video.chapters) else float(video.duration_s)
        out.append(TranscriptSegment(text=chapter.title, start_s=chapter.start_s, end_s=max(end, chapter.start_s)))
    return out


async def ingest_videos(videos: list[VideoMeta], store: VideoStore, provider: TranscriptProvider, embedder: Embedder) -> IngestStats:
    stats = IngestStats(videos_considered=len(videos))
    states = await store.states([v.youtube_id for v in videos])
    failures_in_a_row = 0
    for video in videos:
        state = states.get(video.youtube_id, "unfetched")
        if state == "transcript":
            stats.cache_hits += 1
            stats.ready.append(video.youtube_id)
            continue
        if state == "raw":                                                # paid for earlier, processing never finished: reuse it
            raw = await store.load_raw(video.youtube_id)
            if raw:
                await _store_segments(video, raw, "supadata", store, embedder)
                stats.raw_recovered += 1
                stats.ready.append(video.youtube_id)
                continue
            state = "unfetched"                                            # flag without data (should not happen): ask again
        if state == "none":                                               # asked before, nothing there (negative cache)
            if not video.chapters:
                stats.known_without_transcript += 1
                continue
            await _chapter_fallback(video, store, embedder, stats)
            continue
        # Not fetched yet. YouTube's caption flag is only a hint, so the provider is asked either way (19 Dec).
        stats.provider_calls += 1
        try:
            segments = await provider.fetch(video.youtube_id)
        except BudgetExceeded:
            stats.provider_calls -= 1                                      # refused before any request
            stats.stopped = "budget"
            break
        except ProviderBusy:
            stats.stopped = "busy"
            break
        except NoTranscript:
            stats.no_transcript += 1
            failures_in_a_row = 0
            if video.chapters:
                await _chapter_fallback(video, store, embedder, stats)     # the saved row means "asked, no transcript"
            else:
                await store.save_none(video)
            continue
        except ProviderFailed:
            stats.failed += 1
            failures_in_a_row += 1
            if failures_in_a_row >= MAX_CONSECUTIVE_FAILURES:
                stats.stopped = "failures"
                break
            continue
        failures_in_a_row = 0
        await store.save_raw(video, segments, "supadata")                 # FIRST: the credit is spent, never lose what it bought
        await _store_segments(video, segments, "supadata", store, embedder)
        stats.transcripts_fetched += 1
        stats.ready.append(video.youtube_id)
    return stats


async def _chapter_fallback(video: VideoMeta, store: VideoStore, embedder: Embedder, stats: IngestStats) -> None:
    """Thin, low-confidence transcript from chapter titles. Only used AFTER the provider said there is no transcript."""
    await _store_segments(video, chapters_as_segments(video), "chapters", store, embedder)
    stats.chapters_fallback += 1
    stats.ready.append(video.youtube_id)
    stats.low_confidence.append(video.youtube_id)


async def _store_segments(video: VideoMeta, segments: list[TranscriptSegment], source: str, store: VideoStore, embedder: Embedder) -> None:
    chunks = chunk_transcript(segments)
    vectors = await embedder.embed([c.text for c in chunks])
    await store.save(video, segments, chunks, vectors, source)
