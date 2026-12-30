"""Ingestion helpers for ingest."""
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
        async with self.session_factory() as session, session.begin():          # Commit raw transcript data before later processing.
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
    cache_hits: int = 0
    raw_recovered: int = 0
    known_without_transcript: int = 0
    transcripts_fetched: int = 0
    provider_calls: int = 0
    no_transcript: int = 0
    chapters_fallback: int = 0
    failed: int = 0
    stopped: str | None = None
    ready: list[str] = field(default_factory=list)
    low_confidence: list[str] = field(default_factory=list)


def chapters_as_segments(video: VideoMeta) -> list[TranscriptSegment]:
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
        if state == "raw":                                                # Reuse a paid transcript when processing was interrupted.
            raw = await store.load_raw(video.youtube_id)
            if raw:
                await _store_segments(video, raw, "supadata", store, embedder)
                stats.raw_recovered += 1
                stats.ready.append(video.youtube_id)
                continue
            state = "unfetched"                                            # Retry when the cache says unfetched but has no data.
        if state == "none":                                               # Remember videos that have no transcript.
            if not video.chapters:
                stats.known_without_transcript += 1
                continue
            await _chapter_fallback(video, store, embedder, stats)
            continue
        # Try the provider even when YouTube’s caption flag is absent.
        stats.provider_calls += 1
        try:
            segments = await provider.fetch(video.youtube_id)
        except BudgetExceeded:
            stats.provider_calls -= 1
            stats.stopped = "budget"
            break
        except ProviderBusy:
            stats.stopped = "busy"
            break
        except NoTranscript:
            stats.no_transcript += 1
            failures_in_a_row = 0
            if video.chapters:
                await _chapter_fallback(video, store, embedder, stats)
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
        await store.save_raw(video, segments, "supadata")                 # Save the transcript immediately after spending the credit.
        await _store_segments(video, segments, "supadata", store, embedder)
        stats.transcripts_fetched += 1
        stats.ready.append(video.youtube_id)
    return stats


async def _chapter_fallback(video: VideoMeta, store: VideoStore, embedder: Embedder, stats: IngestStats) -> None:
    await _store_segments(video, chapters_as_segments(video), "chapters", store, embedder)
    stats.chapters_fallback += 1
    stats.ready.append(video.youtube_id)
    stats.low_confidence.append(video.youtube_id)


async def _store_segments(video: VideoMeta, segments: list[TranscriptSegment], source: str, store: VideoStore, embedder: Embedder) -> None:
    chunks = chunk_transcript(segments)
    vectors = await embedder.embed([c.text for c in chunks])
    await store.save(video, segments, chunks, vectors, source)
