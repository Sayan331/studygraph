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
- "raw": a transcript was PAID for and its raw segments are saved, but chunks/vectors are not finished (a crash or error after the
  fetch). Completing it costs no credit: ingest rebuilds chunks from the saved segments. This is why a credit can never be spent twice.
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

State = Literal["transcript", "raw", "none", "unfetched"]


async def video_states(session: AsyncSession, youtube_ids: list[str]) -> dict[str, State]:
    """Cache state of each id (ids we have never seen are 'unfetched')."""
    states: dict[str, State] = {vid: "unfetched" for vid in youtube_ids}
    if not youtube_ids:
        return states
    rows = await session.execute(
        text("""select youtube_id, has_transcript, transcript_source, fetched_at, (raw_segments is not null) as has_raw
                from resources where youtube_id = any(:ids)"""),
        {"ids": list(youtube_ids)})
    for row in rows.mappings().all():
        if row["fetched_at"] is None:
            if row["has_raw"]:
                states[row["youtube_id"]] = "raw"
            continue
        states[row["youtube_id"]] = "transcript" if row["has_transcript"] else ("none" if row["transcript_source"] == "none" else "unfetched")
    return states


async def upsert_video(session: AsyncSession, video: VideoMeta, meta_embedding: list[float] | None = None) -> str:
    """Insert or refresh a video's metadata (never touches its transcript fields). Returns the resource id."""
    row = await session.execute(
        text("""insert into resources (kind, url, youtube_id, title, channel_id, channel_title, duration_s, description, chapters, has_captions, meta_embedding)
                values ('video', :url, :yt, :title, :ch, :chtitle, :dur, :desc, cast(:chapters as jsonb), :caps, cast(:emb as extensions.vector))
                on conflict (youtube_id) do update set
                  title = excluded.title, channel_id = excluded.channel_id, channel_title = excluded.channel_title,
                  duration_s = excluded.duration_s, description = excluded.description, chapters = excluded.chapters,
                  has_captions = excluded.has_captions,
                  meta_embedding = coalesce(excluded.meta_embedding, resources.meta_embedding)
                returning id"""),
        {"url": video.url, "yt": video.youtube_id, "title": video.title, "ch": video.channel_id, "chtitle": video.channel_title,
         "dur": video.duration_s, "desc": video.description, "chapters": json.dumps([c.model_dump() for c in video.chapters]),
         "caps": video.has_captions, "emb": to_pgvector(meta_embedding) if meta_embedding else None})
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


async def save_raw(session: AsyncSession, resource_id: str, segments: list[TranscriptSegment], source: str = "supadata") -> None:
    """Store a freshly paid-for transcript AT ONCE, before any chunking, embedding or judging. `fetched_at` stays empty, so the
    video reads as state "raw" (incomplete) until `save_transcript` finishes it. Call in its own committed transaction."""
    await session.execute(
        text("""update resources set raw_segments = cast(:raw as jsonb), transcript_source = :src
                where id = :r and fetched_at is null"""),
        {"raw": json.dumps([s.model_dump() for s in segments]), "src": source, "r": resource_id})


async def load_raw(session: AsyncSession, youtube_id: str) -> list[TranscriptSegment] | None:
    """The saved raw segments of a video (None if there are none)."""
    row = (await session.execute(text("select raw_segments from resources where youtube_id = :y"), {"y": youtube_id})).first()
    if row is None or row[0] is None:
        return None
    data = row[0] if isinstance(row[0], list) else json.loads(row[0])
    return [TranscriptSegment.model_validate(item) for item in data] or None


async def mark_no_transcript(session: AsyncSession, resource_id: str) -> None:
    """Remember that this video has no transcript, so we never pay to ask again."""
    await session.execute(
        text("update resources set has_transcript = false, transcript_source = 'none', fetched_at = now() where id = :r"),
        {"r": resource_id})


async def top_chunks(session: AsyncSession, query_vector: list[float], limit: int) -> list[dict]:
    """The `limit` chunks closest in meaning to the query among ALL cached transcripts: a plain nearest-neighbour search by cosine
    distance (no WHERE filter), so the HNSW index can serve it. Paid transcripts are thereby reused across concepts and roadmaps.
    Server-side use only: the text must not leave the backend."""
    # pgvector's HNSW search returns at most `hnsw.ef_search` rows (default 40): raise it for this transaction to cover the pool.
    await session.execute(text("select set_config('hnsw.ef_search', :n, true)"), {"n": str(min(max(limit, 40), 1000))})
    # The nearest-neighbour search runs on transcript_chunks ALONE (inner query), so the HNSW index can serve it; the join to
    # `resources` happens afterwards on the few winners. Joining first would make Postgres sort every chunk (measured with EXPLAIN).
    rows = await session.execute(
        text("""select c.id as chunk_id, r.youtube_id, coalesce(r.channel_id, '') as channel_id, c.start_s, c.end_s, c.text,
                       1 - c.dist as similarity, (r.transcript_source = 'chapters') as low_confidence
                from (select id, resource_id, start_s, end_s, text, embedding <=> cast(:q as extensions.vector) as dist
                      from transcript_chunks order by embedding <=> cast(:q as extensions.vector) limit :n) c
                join resources r on r.id = c.resource_id
                order by c.dist"""),
        {"q": to_pgvector(query_vector), "n": limit})
    return [dict(r) for r in rows.mappings().all()]


async def upsert_videos(session: AsyncSession, items: list[tuple[VideoMeta, list[float] | None]]) -> None:
    """Bulk version of upsert_video for catalogues (one round trip instead of one per video)."""
    if not items:
        return
    await session.execute(
        text("""insert into resources (kind, url, youtube_id, title, channel_id, channel_title, duration_s, description, chapters, has_captions, meta_embedding)
                values ('video', :url, :yt, :title, :ch, :chtitle, :dur, :desc, cast(:chapters as jsonb), :caps, cast(:emb as extensions.vector))
                on conflict (youtube_id) do update set
                  title = excluded.title, channel_id = excluded.channel_id, channel_title = excluded.channel_title,
                  duration_s = excluded.duration_s, description = excluded.description, chapters = excluded.chapters,
                  has_captions = excluded.has_captions,
                  meta_embedding = coalesce(excluded.meta_embedding, resources.meta_embedding)"""),
        [{"url": v.url, "yt": v.youtube_id, "title": v.title, "ch": v.channel_id, "chtitle": v.channel_title, "dur": v.duration_s,
          "desc": v.description, "chapters": json.dumps([c.model_dump() for c in v.chapters]),
          "caps": v.has_captions, "emb": to_pgvector(vec) if vec else None} for v, vec in items])


async def known_vectors(session: AsyncSession, youtube_ids: list[str]) -> dict[str, list[float]]:
    """Cached metadata vectors (resources.meta_embedding), so known videos are not embedded again."""
    if not youtube_ids:
        return {}
    rows = await session.execute(
        text("select youtube_id, meta_embedding::text as v from resources where youtube_id = any(:ids) and meta_embedding is not null"),
        {"ids": list(youtube_ids)})
    return {r["youtube_id"]: [float(x) for x in r["v"].strip("[]").split(",")] for r in rows.mappings().all()}


async def save_candidates(session: AsyncSession, roadmap_id: str, concept_id: str, candidates: list[tuple[str, float, dict]]) -> None:
    """Replace a concept's scout result. `candidates` = [(youtube_id, score, signals)]; videos must already exist."""
    await session.execute(text("delete from concept_candidates where concept_id = cast(:c as uuid)"), {"c": concept_id})
    if not candidates:
        return
    await session.execute(
        text("""insert into concept_candidates (roadmap_id, concept_id, resource_id, score, signals)
                select cast(:r as uuid), cast(:c as uuid), id, :score, cast(:sig as jsonb) from resources where youtube_id = :yt
                on conflict (concept_id, resource_id) do update set score = excluded.score, signals = excluded.signals"""),
        [{"r": roadmap_id, "c": concept_id, "yt": yt, "score": score, "sig": json.dumps(signals)} for yt, score, signals in candidates])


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


async def load_catalog(session: AsyncSession, channel_ids: list[str], max_age_days: int) -> dict[str, list[VideoMeta]]:
    """Cached catalogue per channel, only for channels listed within `max_age_days` that have saved videos
    (a channel row alone, e.g. from verify_channels, does not count as a listed catalogue)."""
    if not channel_ids:
        return {}
    fresh = await session.execute(
        text("select channel_id from channels where channel_id = any(:ids) and fetched_at > now() - make_interval(days => :d)"),
        {"ids": list(channel_ids), "d": max_age_days})
    fresh_ids = [r[0] for r in fresh.all()]
    if not fresh_ids:
        return {}
    rows = await session.execute(
        text("""select youtube_id, title, coalesce(description, '') as description, channel_id, coalesce(channel_title, '') as channel_title,
                       coalesce(duration_s, 0) as duration_s, chapters, has_captions
                from resources where channel_id = any(:ids) and kind = 'video'"""), {"ids": fresh_ids})
    out: dict[str, list[VideoMeta]] = {}
    for r in rows.mappings().all():
        chapters = r["chapters"] if isinstance(r["chapters"], list) else json.loads(r["chapters"] or "[]")
        out.setdefault(r["channel_id"], []).append(VideoMeta(
            youtube_id=r["youtube_id"], title=r["title"], description=r["description"], channel_id=r["channel_id"],
            channel_title=r["channel_title"], duration_s=r["duration_s"], has_captions=r["has_captions"], chapters=chapters))
    return out


async def mark_channels_fetched(session: AsyncSession, channel_ids: list[str]) -> None:
    if channel_ids:
        await session.execute(text("update channels set fetched_at = now() where channel_id = any(:ids)"), {"ids": list(channel_ids)})
