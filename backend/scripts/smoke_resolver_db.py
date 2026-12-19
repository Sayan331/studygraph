"""
smoke_resolver_db.py - runs the whole resolve_module pipeline against the REAL database with fake outside services.

Why this file exists: the resolver is unit-tested with in-memory fakes; this proves the production SQL (loading a
module, saving the catalogue, candidates, chunks, judgements, segments) works on Supabase before any credit is spent.
What is real: database, local embedder. What is fake: YouTube (a few made-up videos), transcripts (fixtures), the
judge (a keyword rule, no LLM call), and the ledger (in memory, so no quota rows are touched).
Cleanup: every row it creates is for videos with ids starting 'SMOKE'; they are deleted at the end (candidates,
chunks and judgements go with them) and the module's path steps are put back to empty.

Run from backend/ with the venv active (the server need not run):  python -m scripts.smoke_resolver_db
"""
import asyncio

from sqlalchemy import text

from app.db.session import SessionLocal, engine
from app.ingestion.embedder import FastEmbedder
from app.ingestion.ledger import MemoryLedger
from app.ingestion.transcripts import FixtureProvider
from app.ingestion.channels import load_seed_channels
from app.pipeline import resolver
from app.pipeline.resolve_store import DbResolveStore
from app.pipeline.resolver import Deps, resolve_module
from app.schemas.mapping import ChunkVerdict
from app.schemas.resources import TranscriptSegment, VideoMeta
from app.settings import get_settings

ROADMAP = "b03300fa-df93-4e8b-ae31-86a673012a23"     # the owner's sample roadmap (never deleted; only its path steps are touched and restored)


class FakeYouTube:
    def __init__(self, concepts, channel_id):
        self.videos = [VideoMeta(youtube_id=f"SMOKE{i:02d}", title=f"{c.title} explained", description=f"{c.description}. {' '.join(c.key_terms)}",
                                 channel_id=channel_id, channel_title="Smoke", duration_s=900, has_captions=True)
                       for i, c in enumerate(concepts[:3])]

    async def channel_by_handle(self, handle):
        return None

    async def list_upload_ids(self, playlist, cap):
        return [v.youtube_id for v in self.videos]

    async def video_details(self, ids):
        return [v for v in self.videos if v.youtube_id in ids]


async def main() -> None:
    user_id = str(get_settings().dev_user_id)
    store = DbResolveStore(SessionLocal)
    async with SessionLocal() as s:
        rows = (await s.execute(text("select id, title from modules where roadmap_id = cast(:r as uuid) order by position limit 1"), {"r": ROADMAP})).first()
        module_id = str(rows[0])
    work = await store.load_work(ROADMAP, user_id, module_id)
    print(f"module '{rows[1]}': {len(work.concepts)} concepts, topics {work.topics}")
    seed = load_seed_channels()[0]
    fake_yt = FakeYouTube([w.concept for w in work.concepts], seed.channel_id)
    transcripts = {v.youtube_id: [TranscriptSegment(text=f"{v.title}. {v.description}. This is the explanation of the idea in detail.", start_s=i * 10.0, end_s=i * 10.0 + 10)
                                  for i in range(14)] for v in fake_yt.videos}
    deps = Deps(store=store, youtube=fake_yt, transcripts=FixtureProvider(transcripts), embedder=FastEmbedder(), ledger=MemoryLedger(),
                provider="gemini", api_key="unused", seeds=[seed.model_copy(update={"domains": ["rag", "ai-ml"]})])

    async def fake_judge(concept, chunks, *, provider, api_key):
        words = set(concept.title.lower().split())
        return {c.chunk_id: ChunkVerdict(ref="", coverage=3 if words & set(c.text.lower().split()) else 0, depth="working", clarity=3,
                                         summary="Explains the idea." ) for c in chunks}, "smoke-judge"
    resolver.judge_chunks = fake_judge

    try:
        counts = await resolve_module(deps, roadmap_id=ROADMAP, user_id=user_id, module_id=module_id)
        print("counts:", counts)
        async with SessionLocal() as s:
            seg = (await s.execute(text("""select c.title, p.gap, jsonb_array_length(p.segments) as n,
                    p.segments->0->>'youtube_id' as vid, p.segments->0->>'start_s' as a, p.segments->0->>'end_s' as b
                    from path_steps p join concepts c on c.id = p.concept_id where p.roadmap_id = cast(:r as uuid) and c.module_id = cast(:m as uuid)
                    order by p.position"""), {"r": ROADMAP, "m": module_id})).all()
            for row in seg:
                print(f"  {row[0][:40]:40} gap={row[1]} segments={row[2]} first={row[3]} {row[4]}-{row[5]}")
            cand = (await s.execute(text("select count(*) from concept_candidates where roadmap_id = cast(:r as uuid)"), {"r": ROADMAP})).scalar()
            print("concept_candidates rows:", cand)
        again = await resolve_module(deps, roadmap_id=ROADMAP, user_id=user_id, module_id=module_id)
        print("second run: channels_from_cache", again.get("channels_from_cache"), "youtube listing calls", len(fake_yt.calls) if hasattr(fake_yt, "calls") else "n/a", "| cache_hits", again["cache_hits"], "transcripts_fetched", again["transcripts_fetched"], "judge_calls", again["judge_calls"])
    finally:
        async with SessionLocal() as s, s.begin():
            await s.execute(text("delete from resources where youtube_id like 'SMOKE%'"))
            await s.execute(text("""update path_steps set segments = '[]'::jsonb, gap = false where roadmap_id = cast(:r as uuid)
                                    and concept_id in (select id from concepts where module_id = cast(:m as uuid))"""), {"r": ROADMAP, "m": module_id})
            left = (await s.execute(text("select count(*) from resources where youtube_id like 'SMOKE%'"))).scalar()
        print("cleanup done; SMOKE resources left:", left)
        await engine.dispose()


asyncio.run(main())
