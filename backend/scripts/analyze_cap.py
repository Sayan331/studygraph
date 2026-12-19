"""
analyze_cap.py - read-only: was a chunk cut by the per-video cap? (no LLM calls, no credits, no YouTube units, writes nothing)

For one concept of module 1 of the sample roadmap it replays retrieval and prints, for the chunks of one video inside a time window:
their rank in the nearest-chunk pool, their cached judge verdict, and whether they survive (a) the old plain top-12 and (b) the
current pool-200 + at-most-4-per-video rule. Usage: python -m scripts.analyze_cap "Tokens and Subword Tokenization" zduSFxRajkE 1350 1440
"""
import asyncio
import sys

from sqlalchemy import text

from app.agents.channel_scout import concept_query
from app.agents.segment_judge import concept_key
from app.db import resources_repo as rr
from app.db.session import SessionLocal, engine
from app.ingestion.embedder import FastEmbedder
from app.limits import get_limits
from app.pipeline.resolve_store import DbResolveStore
from app.pipeline.resolver import RetrievedChunk, diversify
from app.settings import get_settings

ROADMAP = "b03300fa-df93-4e8b-ae31-86a673012a23"


async def main(title: str, video: str, start: float, end: float) -> None:
    lim = get_limits().mapper
    async with SessionLocal() as s:
        module_id = (await s.execute(text("select id::text from modules where roadmap_id = cast(:r as uuid) order by position limit 1"), {"r": ROADMAP})).scalar()
    work = await DbResolveStore(SessionLocal).load_work(ROADMAP, get_settings().dev_user_id, module_id)
    concept = next(w.concept for w in work.concepts if w.concept.title == title)
    vector = (await FastEmbedder().embed([concept_query(concept)]))[0]
    async with SessionLocal() as s:
        pool = await rr.top_chunks(s, vector, lim.candidate_pool)
        verdicts = await rr.get_judgements(s, concept_key(concept), [r["chunk_id"] for r in pool])
    chunks = [RetrievedChunk(r["chunk_id"], r["youtube_id"], r["channel_id"], r["start_s"], r["end_s"], r["text"], float(r["similarity"]), r["low_confidence"]) for r in pool]
    old_top = {c.chunk_id for c in chunks[:lim.retrieve_top_chunks]}
    new_top = {c.chunk_id for c in diversify(chunks, lim.max_chunks_per_video, lim.retrieve_top_chunks)}
    print(f"concept: {title} | pool {len(chunks)} | per-video cap {lim.max_chunks_per_video} | keep {lim.retrieve_top_chunks}")
    print("rank  chunk  start-end    sim   verdict(cov/clar)  in plain top-12  in capped top-12")
    for rank, c in enumerate(chunks, 1):
        if c.youtube_id == video and c.start_s < end and c.end_s > start:
            v = verdicts.get(c.chunk_id)
            print(f"{rank:>4}  {c.chunk_id:>5}  {int(c.start_s)//60}:{int(c.start_s)%60:02d}-{int(c.end_s)//60}:{int(c.end_s)%60:02d}  {c.similarity:.3f}  "
                  f"{('%d/%d' % (v.coverage, v.clarity)) if v else 'not judged':>10}   {str(c.chunk_id in old_top):>10}   {str(c.chunk_id in new_top):>10}")
    print("capped top-12 from the same video:", sorted((int(c.start_s) // 60, int(c.start_s) % 60) for c in chunks if c.chunk_id in new_top and c.youtube_id == video))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4])))
