"""
fakes_resolve.py - in-memory stand-ins for the resolver's database store, YouTube client and judge (tests only).
"""
from app.agents.channel_scout import Candidate
from app.ingestion.ingest import MemoryStore
from app.pipeline.resolver import ModulePlan, ModuleWork, RetrievedChunk
from app.schemas.mapping import ChunkVerdict, Segment
from app.schemas.resources import ChannelInfo, VideoMeta


class MemoryResolveStore(MemoryStore):
    def __init__(self, work: ModuleWork | None, today: int = 0, states=None):
        super().__init__(states)
        self.work, self.today = work, today
        self.vectors: dict[str, list[float]] = {}
        self.videos: dict[str, VideoMeta] = {}
        self.candidates: dict[str, list[Candidate]] = {}
        self.judgements: dict[tuple[str, int], ChunkVerdict] = {}
        self.segments: dict[str, list[Segment]] = {}
        self.chunks: list[RetrievedChunk] = []
        self.fresh_channels: set[str] = set()
        self.fallback: dict[str, list] = {}
        self.gap_ids: set[str] | None = None            # None = every concept without segments
        self.plans: list[ModulePlan] | None = None      # None = a roadmap with just the one module in `work`

    async def load_work(self, roadmap_id, user_id, module_id):
        return self.work

    async def load_plans(self, roadmap_id, user_id):
        plans = self.plans or [ModulePlan("m", list(self.work.concepts), len(self.work.concepts))]
        for plan in plans:
            plan.without_video = {w.id for w in plan.concepts if not self.segments.get(w.id)}
        return plans

    async def transcripts_fetched_today(self, user_id):
        return self.today

    async def known_vectors(self, youtube_ids):
        return {v: self.vectors[v] for v in youtube_ids if v in self.vectors}

    async def load_catalog(self, channel_ids, max_age_days):
        return {c: [v for v in self.videos.values() if v.channel_id == c] for c in channel_ids if c in self.fresh_channels}

    async def mark_channels_fetched(self, channel_ids):
        self.fresh_channels |= set(channel_ids)

    async def save_catalog(self, items):
        for video, vector in items:
            self.videos[video.youtube_id], self.vectors[video.youtube_id] = video, vector

    async def save_candidates(self, roadmap_id, concept_id, candidates):
        self.candidates[concept_id] = candidates

    async def save(self, video, segments, chunks, vectors, source):
        await super().save(video, segments, chunks, vectors, source)
        self.chunks = [c for c in self.chunks if c.youtube_id != video.youtube_id]
        for chunk, vec in zip(chunks, vectors):
            self.chunks.append(RetrievedChunk(len(self.chunks) + 1000, video.youtube_id, video.channel_id, chunk.start_s, chunk.end_s,
                                              chunk.text, 0.0, low_confidence=(source == "chapters")))
            self.chunk_vectors[len(self.chunks) + 999] = vec

    chunk_vectors: dict[int, list[float]] = {}

    async def retrieve(self, query_vector, limit):
        scored = []
        for c in self.chunks:
            sim = sum(a * b for a, b in zip(query_vector, self.chunk_vectors[c.chunk_id]))
            scored.append(RetrievedChunk(c.chunk_id, c.youtube_id, c.channel_id, c.start_s, c.end_s, c.text, sim, c.low_confidence))
        return sorted(scored, key=lambda c: -c.similarity)[:limit]

    async def get_judgements(self, key, chunk_ids):
        return {i: self.judgements[(key, i)] for i in chunk_ids if (key, i) in self.judgements}

    async def save_judgements(self, key, verdicts, model):
        for i, v in verdicts.items():
            self.judgements[(key, i)] = v

    async def save_segments(self, roadmap_id, concept_id, segments):
        self.segments[concept_id] = segments
        self.fallback.pop(concept_id, None)              # like the database: the same jsonb column holds both, so saving segments replaces any fallback

    async def gap_concept_ids(self, roadmap_id, module_id, include_filled=False):
        base = self.gap_ids if self.gap_ids is not None else {w.id for w in self.work.concepts if not self.segments.get(w.id)}
        return {i for i in base if include_filled or i not in self.fallback}

    async def save_fallback(self, roadmap_id, concept_id, items):
        self.fallback[concept_id] = items


class FakeYouTube:
    def __init__(self, videos: list[VideoMeta]):
        self.videos, self.calls = videos, []

    async def channel_by_handle(self, handle):
        self.calls.append(("handle", handle))
        return None

    async def list_upload_ids(self, playlist, cap):
        self.calls.append(("uploads", playlist))
        return [v.youtube_id for v in self.videos if v.channel_id == playlist.replace("UU", "UC")]

    async def search_video_ids(self, query, max_results=10):
        self.calls.append(("search", query))
        return [v.youtube_id for v in self.videos][:max_results]

    async def video_details(self, ids):
        self.calls.append(("details", tuple(ids)))
        return [v for v in self.videos if v.youtube_id in ids]
