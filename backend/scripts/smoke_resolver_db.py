"""
smoke_resolver_db.py - runs the whole resolve_module pipeline against the REAL database with fake outside services, and rolls it all back.

Why this file exists: the resolver is unit-tested with in-memory fakes; this proves the production SQL (loading a module, saving the catalogue,
candidates, chunks, judgements, segments) works on Supabase before any credit is spent.
What is real: database, local embedder. What is fake: YouTube (a few made-up videos on a made-up channel), transcripts (fixtures), the judge (a
keyword rule, no LLM call), and the ledger (in memory, so no quota rows are touched).
Safety: it works only on rows it creates itself (a throw-away user, roadmap, module and videos), everything runs inside one transaction that is
never committed (scripts/rollback_only.py), and its store refuses to write for any other roadmap. It never picks up or edits an existing roadmap.
Afterwards it checks through a fresh connection that its rows are gone and the public sample's path is byte for byte what it was.

Run from backend/ with the venv active (the server need not run):  python -m scripts.smoke_resolver_db     (exit code 1 if any check fails)
"""
import asyncio
import sys
from uuid import uuid4

from sqlalchemy import text

from app.db import repo
from app.db.session import engine
from app.ingestion.channels import SeedChannel
from app.ingestion.embedder import FastEmbedder
from app.ingestion.ledger import MemoryLedger
from app.ingestion.transcripts import FixtureProvider
from app.pipeline import resolver
from app.pipeline.resolve_store import DbResolveStore
from app.pipeline.resolver import Deps, resolve_module
from app.schemas.mapping import ChunkVerdict
from app.schemas.profile import Intake
from app.schemas.resources import TranscriptSegment, VideoMeta
from scripts.rollback_only import rollback_only

CONCEPTS = [
    ("chunking", "Text Chunking", "Splitting long documents into small overlapping pieces before they are embedded.", ["chunk size", "overlap"]),
    ("embeddings", "Text Embeddings", "Turning sentences into vectors so that similar meanings are close together.", ["vectors", "cosine similarity"]),
    ("reranking", "Reranking Search Results", "Ordering retrieved passages again with a stronger model before answering.", ["cross encoder"]),
]

failures: list[str] = []


def check(label: str, ok: bool, seen=None) -> None:
    print(("PASS  " if ok else "FAIL  ") + label + ("" if ok or seen is None else f"  (got {seen})"))
    if not ok:
        failures.append(label)


class OwnRowsStore(DbResolveStore):
    """The production store, limited to this run's rows: it writes only for its own roadmap and retrieves only its own videos' chunks."""

    def __init__(self, session_factory, roadmap_id: str, video_prefix: str) -> None:
        super().__init__(session_factory)
        self.roadmap_id, self.video_prefix = roadmap_id, video_prefix

    def _own(self, roadmap_id) -> None:
        if str(roadmap_id) != self.roadmap_id:
            raise RuntimeError("refusing to write to a roadmap this smoke run did not create")

    async def save_segments(self, roadmap_id, concept_id, segments) -> None:
        self._own(roadmap_id)
        await super().save_segments(roadmap_id, concept_id, segments)

    async def save_candidates(self, roadmap_id, concept_id, candidates) -> None:
        self._own(roadmap_id)
        await super().save_candidates(roadmap_id, concept_id, candidates)

    async def save_fallback(self, roadmap_id, concept_id, items) -> None:
        self._own(roadmap_id)
        await super().save_fallback(roadmap_id, concept_id, items)

    async def retrieve(self, query_vector, limit):
        return [c for c in await super().retrieve(query_vector, limit) if c.youtube_id.startswith(self.video_prefix)]


class FakeYouTube:
    def __init__(self, channel_id: str, prefix: str) -> None:
        self.videos = [VideoMeta(youtube_id=f"{prefix}{i}", title=f"{title} explained", description=f"{description} {' '.join(terms)}",
                                 channel_id=channel_id, channel_title="Smoke", duration_s=900, has_captions=True)
                       for i, (_, title, description, terms) in enumerate(CONCEPTS)]

    async def channel_by_handle(self, handle):
        return None

    async def list_upload_ids(self, playlist, cap):
        return [v.youtube_id for v in self.videos]

    async def video_details(self, ids):
        return [v for v in self.videos if v.youtube_id in ids]


async def sample_fingerprint() -> str:
    """One hash over every path step of the public sample (read only)."""
    async with engine.connect() as conn:
        return (await conn.execute(text("""select coalesce(md5(string_agg(p::text, '|' order by p.roadmap_id, p.position)), 'no sample')
                                           from path_steps p join roadmaps r on r.id = p.roadmap_id where r.is_sample"""))).scalar()


async def main() -> None:
    tag = uuid4().hex[:8]
    user_id, channel_id, prefix = str(uuid4()), f"SMOKE_CHANNEL_{tag}", f"SMOKE{tag}"
    before = await sample_fingerprint()
    roadmap_id = ""

    try:
        async with rollback_only(engine) as factory:
            async def sql(query: str, **params):
                async with factory() as s, s.begin():
                    result = await s.execute(text(query), params)
                    return result.fetchall() if result.returns_rows else None

            await sql("insert into auth.users (id, aud, role, email) values (cast(:u as uuid), 'authenticated', 'authenticated', :e)",
                      u=user_id, e=f"resolver-check-{tag}@invalid.example")
            async with factory() as s, s.begin():
                rid, _ = await repo.create_roadmap_and_job(s, user_id, Intake(topics=["rag smoke"]))
            roadmap_id, module_id = str(rid), str(uuid4())
            await sql("insert into modules (id, roadmap_id, title, position) values (cast(:m as uuid), cast(:r as uuid), 'smoke', 1)",
                      m=module_id, r=roadmap_id)
            for position, (slug, title, description, terms) in enumerate(CONCEPTS, start=1):
                cid = str(uuid4())
                await sql("""insert into concepts (id, roadmap_id, module_id, slug, title, level, description, key_terms, est_minutes)
                             values (cast(:c as uuid), cast(:r as uuid), cast(:m as uuid), :s, :t, 'core', :d, cast(:k as text[]), 10)""",
                          c=cid, r=roadmap_id, m=module_id, s=slug, t=f"{title} {tag}", d=description, k=terms)
                await sql("insert into path_steps (roadmap_id, position, concept_id) values (cast(:r as uuid), :p, cast(:c as uuid))",
                          r=roadmap_id, p=position, c=cid)

            store = OwnRowsStore(factory, roadmap_id, prefix)
            youtube = FakeYouTube(channel_id, prefix)
            transcripts = {v.youtube_id: [TranscriptSegment(text=f"{v.title}. {v.description} This explains the idea in detail.",
                                                            start_s=i * 10.0, end_s=i * 10.0 + 10) for i in range(14)] for v in youtube.videos}
            seed = SeedChannel(name="Smoke", handle="@smoke", channel_id=channel_id, title="Smoke", uploads_playlist_id=f"UU{tag}",
                               domains=["rag", "ai-ml"])
            deps = Deps(store=store, youtube=youtube, transcripts=FixtureProvider(transcripts), embedder=FastEmbedder(), ledger=MemoryLedger(),
                        provider="gemini", api_key="unused", seeds=[seed])

            async def fake_judge(concept, chunks, *, provider, api_key):
                words = set(concept.title.lower().split()) - {tag}
                return {c.chunk_id: ChunkVerdict(ref="", coverage=3 if words & set(c.text.lower().split()) else 0, depth="working", clarity=3,
                                                 summary="Explains the idea.") for c in chunks}, "smoke-judge"
            resolver.judge_chunks = fake_judge

            counts = await resolve_module(deps, roadmap_id=roadmap_id, user_id=user_id, module_id=module_id)
            check("every concept got a video", counts["concepts_mapped"] == len(CONCEPTS), counts["concepts_mapped"])
            check("transcripts were saved through the real SQL", counts["transcripts_fetched"] >= 1, counts["transcripts_fetched"])
            rows = await sql("""select p.gap, p.segments->0->>'youtube_id' from path_steps p where p.roadmap_id = cast(:r as uuid)""", r=roadmap_id)
            check("the saved segments point at this run's videos only", all(not gap and (vid or "").startswith(prefix) for gap, vid in rows), rows)
            found = (await sql("select count(*) from concept_candidates where roadmap_id = cast(:r as uuid)", r=roadmap_id))[0][0]
            check("candidates were saved", found >= len(CONCEPTS), found)
            check("another learner cannot load the module", await store.load_work(roadmap_id, str(uuid4()), module_id) is None)
            again = await resolve_module(deps, roadmap_id=roadmap_id, user_id=user_id, module_id=module_id)
            check("a second run buys and judges nothing", (again["transcripts_fetched"], again["judge_calls"]) == (0, 0),
                  (again["transcripts_fetched"], again["judge_calls"]))

        async with engine.connect() as conn:                              # a fresh connection sees only what was really committed
            left = (await conn.execute(text("""select (select count(*) from auth.users where id = cast(:u as uuid))
                        + (select count(*) from roadmaps where id = cast(:r as uuid))
                        + (select count(*) from resources where youtube_id like :y)
                        + (select count(*) from segment_judgements where concept_key like :k)"""),
                    {"u": user_id, "r": roadmap_id, "y": f"{prefix}%", "k": f"%{tag}%"})).scalar()
        check("nothing of this run was kept", left == 0, left)
        check("the public sample's path is unchanged", await sample_fingerprint() == before)
    finally:
        await engine.dispose()

    print("\nall checks passed" if not failures else f"\n{len(failures)} check(s) FAILED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
