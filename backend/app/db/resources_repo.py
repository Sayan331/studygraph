"""
resources_repo.py - the shared video cache: videos, their transcripts and chunk vectors.

Why this file exists:
- A video is fetched ONCE for all users (. These functions are the only place that
  reads and writes `resources` and `transcript_chunks`, so the "never fetch twice" rules live in one spot.
- Kept apart from `repo.py` (roadmaps and jobs) so each file stays readable.

Cache states of a video (`video_states`):
- "transcript": transcript, chunks and vectors are saved and complete -> free to use.
- "none": we asked and there is no transcript (no captions). Remembered (`transcript_source = 'none'`) so we
  never pay to ask again. (A plain text value in an existing column: no schema change.)
- "unfetched": known from the YouTube API (metadata only) or not known at all.

Things a beginner may find surprising:
- `fetched_at` is written LAST, in the same transaction as the chunks. A video with `fetched_at` set is therefore
  complete; a crash halfway leaves nothing behind (the transaction rolls back).
- Two jobs may want the same video at once. `pg_advisory_xact_lock` makes the second wait, then see the result.
- `raw_segments` keeps the original caption lines, so chunking can be redone later without paying again.
- Nothing here is returned by an API endpoint.
"""
import json
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.embedder import to_pgvector
from app.schemas.mapping import ChunkVerdict
from app.schemas.resources import Chunk, TranscriptSegment, VideoMeta

State = Literal["transcript", "none", "unfetched"]


async def video_states(session: AsyncSession, youtube_ids: list[str]) -> dict[str, State]:
    """Cache state of each id (ids we have never seen are 'unfetched')."""
    states: dict[str, State] = {vid: "unfetched" for vid in youtube_ids}
    if not youtube_ids:
        return states
    rows = await session.execute(
        text("select youtube_id, has_transcript, transcript_source, fetched_at from resources where youtube_id = any(:ids)"),
        {"ids": list(youtube_ids)})
    for row in rows.mappings().all():
        if row["fetched_at"] is None:
            continue
        states[row["youtube_id"]] = "transcript" if row["has_transcript"] else ("none" if row["transcript_source"] == "none" else "unfetched")
    return states


async def upsert_video(session: AsyncSession, video: VideoMeta, meta_embedding: list[float] | None = None) -> str:
    """Insert or refresh a video's metadata (never touches its transcript fields). Returns the resource id."""
    row = await session.execute(
        text("""insert into resources (kind, url, youtube_id, title, channel_id, channel_title, duration_s, description, chapters, meta_embedding)
                values ('video', :url, :yt, :title, :ch, :chtitle, :dur, :desc, cast(:chapters as jsonb), cast(:emb as extensions.vector))
                on conflict (youtube_id) do update set
                  title = excluded.title, channel_id = excluded.channel_id, channel_title = excluded.channel_title,
                  duration_s = excluded.duration_s, description = excluded.description, chapters = excluded.chapters,
                  meta_embedding = coalesce(excluded.meta_embedding, resources.meta_embedding)
                returning id"""),
        {"url": video.url, "yt": video.youtube_id, "title": video.title, "ch": video.channel_id, "chtitle": video.channel_title,
         "dur": video.duration_s, "desc": video.description, "chapters": json.dumps([c.model_dump() for c in video.chapters]),
         "emb": to_pgvector(meta_embedding) if meta_embedding else None})
    return str(row.mappings().first()["id"])


async def save_transcript(
    session: AsyncSession, resource_id: str, segments: list[TranscriptSegment], chunks: list[Chunk],
    vectors: list[list[float]], source: str = "supadata",
) -> None:
    """Save raw segments, chunks and vectors, and mark the video complete. Call inside `session.begin()`:
    the caller's transaction makes it all-or-nothing."""
    if len(chunks) != len(vectors):
        raise ValueError("Every chunk needs exactly one vector.")
    await session.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"resource:{resource_id}"})
    await session.execute(text("delete from transcript_chunks where resource_id = :r"), {"r": resource_id})
    if chunks:
        await session.execute(
            text("""insert into transcript_chunks (resource_id, start_s, end_s, text, embedding)
                    values (:r, :s, :e, :t, cast(:v as extensions.vector))"""),
            [{"r": resource_id, "s": c.start_s, "e": c.end_s, "t": c.text, "v": to_pgvector(v)} for c, v in zip(chunks, vectors)])
    await session.execute(
        text("""update resources set raw_segments = cast(:raw as jsonb), has_transcript = true, transcript_source = :src, fetched_at = now()
                where id = :r"""),
        {"raw": json.dumps([s.model_dump() for s in segments]), "src": source, "r": resource_id})


async def mark_no_transcript(session: AsyncSession, resource_id: str) -> None:
    """Remember that this video has no transcript, so we never pay to ask again."""
    await session.execute(
        text("update resources set has_transcript = false, transcript_source = 'none', fetched_at = now() where id = :r"),
        {"r": resource_id})


async def top_chunks(session: AsyncSession, query_vector: list[float], resource_ids: list[str], limit: int) -> list[dict]:
    """The `limit` chunks closest in meaning to the query, among the given videos (cosine distance, uses the HNSW index
    when it helps). Server-side use only: the text must not leave the backend."""
    rows = await session.execute(
        text("""select id, resource_id, start_s, end_s, text, 1 - (embedding <=> cast(:q as extensions.vector)) as similarity
                from transcript_chunks where resource_id = any(cast(:ids as uuid[]))
                order by embedding <=> cast(:q as extensions.vector) limit :n"""),
        {"q": to_pgvector(query_vector), "ids": resource_ids, "n": limit})
    return [dict(r) for r in rows.mappings().all()]


async def get_judgements(session: AsyncSession, concept_key: str, chunk_ids: list[int]) -> dict[int, ChunkVerdict]:
    """Cached verdicts for (concept, chunk) pairs, shared across roadmaps. `summary` is stored in the `evidence` column."""
    if not chunk_ids:
        return {}
    rows = await session.execute(
        text("""select chunk_id, coverage, depth, clarity, evidence from segment_judgements
                where concept_key = :k and chunk_id = any(:ids)"""),
        {"k": concept_key, "ids": list(chunk_ids)})
    return {r["chunk_id"]: ChunkVerdict(ref="", coverage=r["coverage"], depth=r["depth"], clarity=r["clarity"], summary=r["evidence"])
            for r in rows.mappings().all()}


async def save_judgements(session: AsyncSession, concept_key: str, verdicts: dict[int, ChunkVerdict], model: str) -> None:
    if not verdicts:
        return
    await session.execute(
        text("""insert into segment_judgements (concept_key, chunk_id, coverage, depth, clarity, evidence, model)
                values (:k, :c, :cov, :d, :cl, :ev, :m) on conflict (concept_key, chunk_id) do nothing"""),
        [{"k": concept_key, "c": cid, "cov": v.coverage, "d": v.depth, "cl": v.clarity, "ev": v.summary, "m": model}
         for cid, v in verdicts.items()])
