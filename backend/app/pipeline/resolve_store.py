"""
resolve_store.py - the real database behind the resolver (`ResolveStore`, see pipeline/resolver.py).

Why this file exists:
- The resolver talks to a store interface so it can be tested with fakes. This class is the production
  implementation: every method is one short transaction on its own session (a crash keeps finished work).
- It only translates between the resolver's objects and the SQL in `db/repo.py` and `db/resources_repo.py`.
"""
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.channel_scout import Candidate
from app.db import repo
from app.db import resources_repo as rr
from app.ingestion.ingest import DbStore
from app.pipeline.resolver import ConceptWork, ModulePlan, ModuleWork, RetrievedChunk
from app.schemas.graph import Concept
from app.schemas.mapping import ChunkVerdict, Segment
from app.schemas.resources import VideoMeta


def _concept(row: dict, module_slug: str = "module") -> Concept:
    return Concept(slug=row["slug"], title=row["title"], module=module_slug, level=row["level"], description=row["description"],
                   why_it_matters=row["why_it_matters"] or "-", relates_to_summary=row["relates_to_summary"] or "-",
                   key_terms=list(row["key_terms"])[:10], est_minutes=max(5, row["est_minutes"] or 5))


class DbResolveStore(DbStore):
    def __init__(self, session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]]) -> None:
        super().__init__(session_factory)

    async def load_work(self, roadmap_id, user_id, module_id) -> ModuleWork | None:
        async with self.session_factory() as session:
            rows = await repo.load_module_rows(session, roadmap_id, user_id, module_id)
        if rows is None:
            return None
        usable = [r for r in rows["concepts"] if r["description"]]            # '' = details missing after a failed job
        return ModuleWork(topics=rows["topics"], preferred_channels=list(rows["intake"].get("preferred_channels", [])),
                          concepts=[ConceptWork(str(r["id"]), _concept(r)) for r in usable],
                          skipped_no_details=len(rows["concepts"]) - len(usable))

    async def load_plans(self, roadmap_id, user_id) -> list[ModulePlan]:
        async with self.session_factory() as session:
            rows = await repo.load_plan_rows(session, roadmap_id, user_id)
        plans: dict[str, ModulePlan] = {}
        for r in rows:
            plan = plans.setdefault(str(r["module_id"]), ModulePlan(str(r["module_id"]), [], 0, True))
            plan.size += 1
            plan.prepared = plan.prepared and bool(r["built"])
            if not r["has_video"]:
                plan.without_video.add(str(r["id"]))
            if r["description"]:
                plan.concepts.append(ConceptWork(str(r["id"]), _concept(r)))
        return list(plans.values())

    async def transcripts_fetched_today(self, user_id) -> int:
        async with self.session_factory() as session:
            return await repo.transcripts_fetched_today(session, user_id)

    async def known_vectors(self, youtube_ids):
        async with self.session_factory() as session:
            return await rr.known_vectors(session, youtube_ids)

    async def save_catalog(self, items: list[tuple[VideoMeta, list[float]]]) -> None:
        async with self.session_factory() as session, session.begin():
            await rr.upsert_videos(session, items)

    async def load_catalog(self, channel_ids, max_age_days):
        async with self.session_factory() as session:
            return await rr.load_catalog(session, channel_ids, max_age_days)

    async def mark_channels_fetched(self, channel_ids) -> None:
        async with self.session_factory() as session, session.begin():
            await rr.mark_channels_fetched(session, channel_ids)

    async def save_candidates(self, roadmap_id, concept_id, candidates: list[Candidate]) -> None:
        async with self.session_factory() as session, session.begin():
            await rr.save_candidates(session, roadmap_id, concept_id, [(c.youtube_id, c.similarity, c.signals) for c in candidates])

    async def retrieve(self, query_vector, limit) -> list[RetrievedChunk]:
        async with self.session_factory() as session:
            rows = await rr.top_chunks(session, query_vector, limit)
        return [RetrievedChunk(int(r["chunk_id"]), r["youtube_id"], r["channel_id"], float(r["start_s"]), float(r["end_s"]), r["text"],
                               float(r["similarity"]), bool(r["low_confidence"])) for r in rows]

    async def get_judgements(self, key, chunk_ids) -> dict[int, ChunkVerdict]:
        async with self.session_factory() as session:
            return await rr.get_judgements(session, key, chunk_ids)

    async def save_judgements(self, key, verdicts, model) -> None:
        async with self.session_factory() as session, session.begin():
            await rr.save_judgements(session, key, verdicts, model)

    async def gap_concept_ids(self, roadmap_id, module_id, include_filled=False) -> set[str]:
        async with self.session_factory() as session:
            return await repo.gap_concept_ids(session, roadmap_id, module_id, include_filled)

    async def save_fallback(self, roadmap_id, concept_id, items) -> None:
        async with self.session_factory() as session, session.begin():
            await repo.save_path_fallback(session, roadmap_id, concept_id, [i.model_dump() for i in items])

    async def save_segments(self, roadmap_id, concept_id, segments: list[Segment]) -> None:
        async with self.session_factory() as session, session.begin():
            await repo.save_path_segments(session, roadmap_id, concept_id, [s.model_dump() for s in segments])
