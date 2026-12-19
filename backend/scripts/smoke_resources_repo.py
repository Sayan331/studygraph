"""
smoke_resources_repo.py - proves the video-cache SQL works on the real database, then rolls everything back.

Why this file exists: unit tests use a fake session, which cannot catch a wrong SQL cast or a pgvector detail.
This script inserts a fake video with a fake transcript (real local embedder), reads it back, searches it, and
ROLLS BACK, so no row is kept. No network quota is spent (YouTube and Supadata are not called).

Run from backend/ with the venv active:  python -m scripts.smoke_resources_repo
"""
import asyncio

from app.db import resources_repo as rr
from app.db.session import SessionLocal, engine
from app.ingestion.chunker import chunk_transcript
from app.ingestion.embedder import FastEmbedder
from app.schemas.resources import TranscriptSegment, VideoMeta

LINES = [
    "Retrieval augmented generation retrieves documents and gives them to the language model as context.",
    "Chunking splits long documents into small pieces so each piece can be embedded and searched.",
    "Sourdough bread needs flour, water, salt and a long slow fermentation overnight.",
    "Vector databases store embeddings and find the nearest neighbours using approximate search.",
]


async def main() -> None:
    segments = [TranscriptSegment(text=LINES[i % 4] + " ", start_s=i * 20.0, end_s=i * 20.0 + 20) for i in range(24)]
    chunks = chunk_transcript(segments)
    embedder = FastEmbedder()
    vectors = await embedder.embed([c.text for c in chunks])
    query = (await embedder.embed(["Text chunking. Splitting documents into chunks for retrieval. Key terms: chunk size"]))[0]
    video = VideoMeta(youtube_id="SMOKE_TEST_01", title="Smoke test video", channel_id="UCsmoke", duration_s=480)

    async with SessionLocal() as session:
        try:
            before = await rr.video_states(session, ["SMOKE_TEST_01"])
            rid = await rr.upsert_video(session, video, meta_embedding=query)
            mid = await rr.video_states(session, ["SMOKE_TEST_01"])
            await rr.save_raw(session, rid, segments, "supadata")
            raw_state = await rr.video_states(session, ["SMOKE_TEST_01"])
            raw_back = await rr.load_raw(session, "SMOKE_TEST_01")
            print("raw lifecycle: state after save_raw", raw_state, "| segments read back", len(raw_back or []), "of", len(segments))
            await rr.save_transcript(session, rid, segments, chunks, vectors)
            after = await rr.video_states(session, ["SMOKE_TEST_01"])
            hits = await rr.top_chunks(session, query, ["SMOKE_TEST_01"], 3)
            await rr.mark_no_transcript(session, rid)
            marked = await rr.video_states(session, ["SMOKE_TEST_01"])
            print("states: before", before, "| after upsert", mid, "| after save", after, "| after mark_no_transcript", marked)
            print(f"{len(segments)} segments -> {len(chunks)} chunks; top hits (similarity, start-end):")
            for h in hits:
                print(f"  {h['similarity']:.3f}  {h['start_s']:.0f}-{h['end_s']:.0f}s  {h['text'][:60]!r}")
        finally:
            await session.rollback()                                # nothing is kept
    async with SessionLocal() as session:
        left = await session.execute(rr.text("select count(*) from resources where youtube_id = 'SMOKE_TEST_01'"))
        print("rows left after rollback:", left.scalar())
    await engine.dispose()


asyncio.run(main())
