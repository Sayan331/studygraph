"""
resolver.py - the `resolve_module` pipeline: find videos, get transcripts, map segments to concepts.

Why this file exists:
- Planning a roadmap only names concepts. Resolving a module attaches to each of its concepts the exact
  timestamped video segments that teach it. Steps, each testable alone:
    1. scout    - build a catalogue of videos from trusted channels (YouTube API, cheap) and rank candidates per concept
    2. funnel - choose at most N videos to fetch transcripts for (credits are scarce), cached videos are free
    3. ingest   - transcript -> chunks -> vectors -> saved (skipped when cached)
    4. map      - per concept: retrieve ~12 closest chunks, one cheap LLM call judges them, code merges and scores
- All outside contact goes through injected parts (`Deps`) and one `ResolveStore`, so the whole flow runs in tests
  with fakes and no network (tests/test_resolver.py).
- It returns plain counts (`videos_considered`, `transcripts_fetched`, `cache_hits`, `credits_used`, `units_used`...)
  computed in code, for the job row. Transcript text never leaves this module's storage calls.
"""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

from app.agents.channel_scout import Candidate, concept_query, is_usable, scout
from app.agents.segment_judge import JudgeChunk, concept_key, judge_chunks
from app.algorithms.funnel import select_videos
from app.algorithms.segments import JudgedChunk, merge_and_score
from app.ingestion.channels import SeedChannel, fallback_channels, load_seed_channels, match_preferred, select_channels
from app.ingestion.embedder import Embedder
from app.ingestion.ingest import IngestStats, VideoStore, ingest_videos
from app.ingestion.ledger import BudgetExceeded, Ledger, zero_budget
from app.ingestion.transcripts import TranscriptProvider
from app.ingestion.youtube import YouTubeError
from app.limits import get_limits
from app.schemas.graph import Concept
from app.schemas.mapping import ChunkVerdict, Segment
from app.schemas.resources import ChannelInfo, VideoMeta

log = logging.getLogger("studygraph.resolver")

MIN_VIDEO_SECONDS = 240          # shorter videos are shorts/trailers, not lessons
MAX_VIDEO_SECONDS = 6 * 3600     # longer ones are streams/courses we cannot sensibly chunk and pay for
PREFERRED_FUNNEL_BONUS = 0.1     # nudges the funnel to spend credits on the learner's own channels


@dataclass
class ConceptWork:
    id: str
    concept: Concept


@dataclass
class ModuleWork:
    topics: list[str]
    preferred_channels: list[str]
    concepts: list[ConceptWork]
    skipped_no_details: int = 0


@dataclass
class RetrievedChunk:
    chunk_id: int
    youtube_id: str
    channel_id: str
    start_s: float
    end_s: float
    text: str
    similarity: float
    low_confidence: bool = False


class YouTubeLike(Protocol):
    async def channel_by_handle(self, handle: str) -> ChannelInfo | None: ...
    async def list_upload_ids(self, uploads_playlist_id: str, cap: int) -> list[str]: ...
    async def video_details(self, video_ids: list[str]) -> list[VideoMeta]: ...


class ResolveStore(VideoStore, Protocol):
    async def load_work(self, roadmap_id: str, user_id: str, module_id: str) -> ModuleWork | None: ...
    async def transcripts_fetched_today(self, user_id: str) -> int: ...
    async def known_vectors(self, youtube_ids: list[str]) -> dict[str, list[float]]: ...
    async def load_catalog(self, channel_ids: list[str], max_age_days: int) -> dict[str, list[VideoMeta]]: ...
    async def mark_channels_fetched(self, channel_ids: list[str]) -> None: ...
    async def save_catalog(self, items: list[tuple[VideoMeta, list[float]]]) -> None: ...
    async def save_candidates(self, roadmap_id: str, concept_id: str, candidates: list[Candidate]) -> None: ...
    async def retrieve(self, query_vector: list[float], limit: int) -> list[RetrievedChunk]: ...
    async def get_judgements(self, key: str, chunk_ids: list[int]) -> dict[int, ChunkVerdict]: ...
    async def save_judgements(self, key: str, verdicts: dict[int, ChunkVerdict], model: str) -> None: ...
    async def save_segments(self, roadmap_id: str, concept_id: str, segments: list[Segment]) -> None: ...


@dataclass
class Deps:
    store: ResolveStore
    youtube: YouTubeLike
    transcripts: TranscriptProvider
    embedder: Embedder
    ledger: Ledger
    provider: str                       # LLM provider name, e.g. 'gemini'
    api_key: str                        # the learner's key: used for the judge calls only, never stored
    seeds: list[SeedChannel] = field(default_factory=load_seed_channels)
    credits_left: Callable[[], Awaitable[int]] | None = None     # credits this ROADMAP may still spend (pipeline/credit_guard.py); None = no roadmap cap


class ResolveError(Exception):
    """The module cannot be resolved (for example it does not exist). `kind` goes to the job row."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


async def _build_catalog(deps: Deps, channels: list[tuple[str, str]], counts: dict[str, int]) -> tuple[list[VideoMeta], list[str]]:
    """Videos from the given (channel_id, uploads_playlist_id) pairs. Channels listed within `channel_refresh_days` are read
    from the database (0 YouTube units). A failing channel is skipped; a spent daily budget stops the listing early and the
    run continues with what was found. Returns (videos, channel ids that were freshly listed)."""
    cap = get_limits().youtube.channel_upload_cap
    cached = await deps.store.load_catalog([c for c, _ in channels], get_limits().youtube.channel_refresh_days)
    found: dict[str, VideoMeta] = {}
    listed: list[str] = []
    for channel_id, playlist in channels:
        if channel_id in cached:
            counts["channels_from_cache"] = counts.get("channels_from_cache", 0) + 1
            found.update({v.youtube_id: v for v in cached[channel_id]})
            continue
        try:
            ids = await deps.youtube.list_upload_ids(playlist, cap)
            for video in await deps.youtube.video_details(ids):
                if MIN_VIDEO_SECONDS <= video.duration_s <= MAX_VIDEO_SECONDS:
                    found[video.youtube_id] = video
            listed.append(channel_id)
        except BudgetExceeded:
            counts["catalog_stopped_by_budget"] = 1
            break
        except YouTubeError as exc:
            log.warning("channel %s skipped: %s", channel_id, exc)
            counts["channels_failed"] = counts.get("channels_failed", 0) + 1
    return list(found.values()), listed


async def _pick_channels(deps: Deps, work: ModuleWork, counts: dict[str, int]) -> tuple[list[tuple[str, str]], list[tuple[str, str]], set[str]]:
    chosen = select_channels(work.topics, deps.seeds)
    matched, leftovers = match_preferred(work.preferred_channels, deps.seeds)
    extra: list[ChannelInfo] = []
    for raw in leftovers:
        if raw.startswith("@"):
            try:
                info = await deps.youtube.channel_by_handle(raw)
            except (YouTubeError, BudgetExceeded):
                info = None
            if info:
                extra.append(info)
                continue
        counts["preferred_unmatched"] = counts.get("preferred_unmatched", 0) + 1
    preferred_ids = {c.channel_id for c in matched} | {c.channel_id for c in extra}
    pairs: dict[str, str] = {c.channel_id: c.uploads_playlist_id for c in matched}      # preferred first
    pairs.update({c.channel_id: c.uploads_playlist_id for c in extra if c.uploads_playlist_id})
    pairs.update({c.channel_id: c.uploads_playlist_id for c in chosen})
    second = {c.channel_id: c.uploads_playlist_id for c in fallback_channels(work.topics, deps.seeds) if c.channel_id not in pairs}
    return list(pairs.items()), list(second.items()), preferred_ids


def diversify(chunks: list[RetrievedChunk], per_video: int, limit: int) -> list[RetrievedChunk]:
    """Best-first, at most `per_video` chunks from any one video, at most `limit` in total (pure function: counts are code's job)."""
    taken: dict[str, int] = {}
    kept: list[RetrievedChunk] = []
    for chunk in sorted(chunks, key=lambda c: -c.similarity):
        if taken.get(chunk.youtube_id, 0) >= per_video:
            continue
        taken[chunk.youtube_id] = taken.get(chunk.youtube_id, 0) + 1
        kept.append(chunk)
        if len(kept) == limit:
            break
    return kept


async def map_concepts(deps: Deps, roadmap_id: str, works: list[ConceptWork], preferred_ids: set[str], counts: dict[str, int],
                       totals: dict[str, int], save_empty: bool = True) -> set[str]:
    """Map concepts to segments from ALL cached transcripts (retrieve -> judge fresh chunks -> merge and score -> save). Returns the
    slugs that got at least one segment. `save_empty=False` leaves a concept with no result untouched (the gap filler's video-only retry
    must not wipe the article a concept already has). Used by the resolve job and by the gap filler, so both behave the same."""
    limits = get_limits()
    mapped: set[str] = set()
    query_vectors = await deps.embedder.embed([concept_query(w.concept) for w in works])
    for w, qvec in zip(works, query_vectors):
        # ALL cached transcripts compete for every concept: paid transcripts are reused across concepts and roadmaps
        # look wide, then keep at most N chunks per video so one long video cannot crowd out the rest
        chunks = diversify(await deps.store.retrieve(qvec, limits.mapper.candidate_pool), limits.mapper.max_chunks_per_video,
                           limits.mapper.retrieve_top_chunks)
        key = concept_key(w.concept)
        verdicts = await deps.store.get_judgements(key, [c.chunk_id for c in chunks])
        fresh_chunks = sorted((c for c in chunks if c.chunk_id not in verdicts), key=lambda c: -c.similarity)
        todo = [JudgeChunk(c.chunk_id, c.start_s, c.end_s, c.text) for c in fresh_chunks[:limits.mapper.max_chunks_to_judge]]
        counts["chunks_over_judge_cap"] = counts.get("chunks_over_judge_cap", 0) + len(fresh_chunks) - len(todo)
        if todo:
            if zero_budget():                  # a judge call spends a free-tier LLM request: refuse in a no-spend run
                raise BudgetExceeded("llm_judge_calls", 0, len(todo), 0)
            fresh, model = await judge_chunks(w.concept, todo, provider=deps.provider, api_key=deps.api_key)
            totals["judge_calls"] += 1
            await deps.store.save_judgements(key, fresh, model)
            verdicts.update(fresh)
        judged = [JudgedChunk(c.youtube_id, c.start_s, c.end_s, verdicts[c.chunk_id], c.channel_id in preferred_ids, c.low_confidence)
                  for c in chunks if c.chunk_id in verdicts]          # chunks over the judge cap are not used this run
        segments = merge_and_score(judged, w.concept.level)
        if segments or save_empty:
            await deps.store.save_segments(roadmap_id, w.id, segments)
        if segments:
            mapped.add(w.concept.slug)
    return mapped


async def resolve_module(
    deps: Deps, *, roadmap_id: str, user_id: str, module_id: str, on_stage: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, int]:
    """Resolve one module. Returns counts for the job row. Raises ResolveError / BudgetExceeded / LLMError."""
    limits = get_limits()

    async def stage(name: str) -> None:
        if on_stage:
            await on_stage(name)

    work = await deps.store.load_work(roadmap_id, user_id, module_id)
    if work is None:
        raise ResolveError("not_found", "That module does not exist in this roadmap.")
    if not work.concepts:
        raise ResolveError("nothing_to_do", "This module has no concepts with details yet.")
    youtube_before = await deps.ledger.used("youtube_units")
    credits_before = await deps.ledger.used("supadata_credits")
    counts: dict[str, int] = {"concepts": len(work.concepts), "skipped_no_details": work.skipped_no_details}

    # 1. scout -----------------------------------------------------------------------------------------------
    await stage("scouting")
    channel_pairs, second_pairs, preferred_ids = await _pick_channels(deps, work, counts)
    concepts = [w.concept for w in work.concepts]
    catalog, listed = await _build_catalog(deps, channel_pairs, counts)
    counts["videos_in_catalog"] = len(catalog)
    candidates, vectors = await scout(concepts, catalog, deps.embedder, preferred_ids,
                                      known_vectors=await deps.store.known_vectors([v.youtube_id for v in catalog]))
    # Second tier (changed 19 Dec): concepts nothing in the first-tier channels matched look in the broader channels.
    unmatched = [c for c in concepts if not candidates.get(c.slug)]
    if unmatched and second_pairs:
        units_before = await deps.ledger.used("youtube_units")
        extra_catalog, extra_listed = await _build_catalog(deps, second_pairs, counts)
        counts["fallback_units"] = await deps.ledger.used("youtube_units") - units_before
        counts["fallback_concepts"] = len(unmatched)
        known = await deps.store.known_vectors([v.youtube_id for v in extra_catalog])
        extra_candidates, extra_vectors = await scout(unmatched, extra_catalog, deps.embedder, preferred_ids, known_vectors=known)
        for slug, found in extra_candidates.items():
            candidates[slug] = found
        counts["fallback_concepts_matched"] = sum(1 for found in extra_candidates.values() if found)
        known_ids = {v.youtube_id for v in catalog}
        catalog += [v for v in extra_catalog if v.youtube_id not in known_ids]
        vectors.update(extra_vectors)
        listed += extra_listed
        counts["videos_in_catalog"] = len(catalog)
    await deps.store.save_catalog([(v, vectors[v.youtube_id]) for v in catalog if v.youtube_id in vectors])
    await deps.store.mark_channels_fetched(listed)
    for w in work.concepts:
        await deps.store.save_candidates(roadmap_id, w.id, candidates.get(w.concept.slug, []))
    by_id = {v.youtube_id: v for v in catalog}
    counts["videos_considered"] = len({c.youtube_id for cs in candidates.values() for c in cs})

    # 2-4. funnel -> ingest -> map, as a function so it can run twice: on all concepts, then again on the concepts that stayed gaps
    mapped_slugs: set[str] = set()
    totals = {"cache_hits": 0, "transcripts_fetched": 0, "no_transcript": 0, "chapters_fallback": 0, "ingest_failed": 0, "videos_ready": 0,
              "videos_selected": 0, "judge_calls": 0}
    already_today = await deps.store.transcripts_fetched_today(user_id)
    budget = max(0, min(limits.supadata.transcripts_per_roadmap, limits.supadata.transcripts_per_user_per_day - already_today))
    if deps.credits_left is not None:
        budget = min(budget, await deps.credits_left())                  # the roadmap's own ceiling over all its jobs
    counts["transcript_budget"], counts["chapter_only_budget"] = budget, limits.funnel.chapter_only_per_resolve
    slots_used = 0                                                    # provider requests so far in this job (a request may cost a credit)

    async def funnel_ingest_map(works: list[ConceptWork], cands: dict[str, list[Candidate]], pool: dict[str, VideoMeta]) -> None:
        nonlocal slots_used
        states = await deps.store.states(list(pool))
        weight = limits.funnel.unflagged_caption_weight                 # YouTube's caption flag is a hint, not a fact
        scores: dict[str, dict[str, float]] = {}
        for w in works:
            scores[w.concept.slug] = {
                c.youtube_id: (c.similarity + (PREFERRED_FUNNEL_BONUS if c.preferred else 0.0)) * (1.0 if pool[c.youtube_id].has_captions else weight)
                for c in cands.get(w.concept.slug, []) if not (states.get(c.youtube_id) == "none" and not pool[c.youtube_id].chapters)}
        # free videos: asked before and known to have no transcript, rebuilt from chapter titles (0 credits)
        chapter_only = {v for v, video in pool.items() if states.get(v) == "none" and video.chapters}
        chosen = select_videos(scores, {v for v, st in states.items() if st in ("transcript", "raw")}, max(0, budget - slots_used), chapter_only,
                               limits.funnel.chapter_only_per_resolve)
        totals["videos_selected"] += len(chosen.fetch) + len(chosen.use_cached) + len(chosen.chapters)
        await stage("ingesting")
        stats: IngestStats = await ingest_videos([pool[v] for v in chosen.use_cached + chosen.fetch + chosen.chapters], deps.store, deps.transcripts, deps.embedder)
        slots_used += stats.provider_calls
        for key, value in (("cache_hits", stats.cache_hits), ("transcripts_fetched", stats.transcripts_fetched), ("no_transcript", stats.no_transcript),
                           ("chapters_fallback", stats.chapters_fallback), ("ingest_failed", stats.failed), ("videos_ready", len(stats.ready))):
            totals[key] += value
        if stats.stopped:
            counts["ingest_stopped_" + stats.stopped] = 1

        await stage("mapping")
        mapped_slugs.update(await map_concepts(deps, roadmap_id, works, preferred_ids, counts, totals))

    by_id = {v.youtube_id: v for v in catalog}
    counts["videos_considered"] = len({c.youtube_id for cs in candidates.values() for c in cs})
    await funnel_ingest_map(work.concepts, candidates, by_id)

    # 5. post-judging fallback (approved 19 Dec): concepts that are STILL gaps after judging look in the broader ai-ml channels,
    #    unless they already did (the pre-judging tier-2 pass covers concepts with no candidate at all).
    gaps = [w for w in work.concepts if w.concept.slug not in mapped_slugs]
    retry = [w for w in gaps if w.concept not in unmatched]
    if retry and second_pairs:
        await stage("scouting")
        units_before = await deps.ledger.used("youtube_units")
        extra_catalog, extra_listed = await _build_catalog(deps, second_pairs, counts)
        counts["post_judging_units"] = await deps.ledger.used("youtube_units") - units_before
        counts["post_judging_concepts"] = len(retry)
        extra_candidates, extra_vectors = await scout([w.concept for w in retry], extra_catalog, deps.embedder, preferred_ids,
                                                      known_vectors=await deps.store.known_vectors([v.youtube_id for v in extra_catalog]))
        await deps.store.save_catalog([(v, extra_vectors[v.youtube_id]) for v in extra_catalog if v.youtube_id in extra_vectors])
        await deps.store.mark_channels_fetched(extra_listed)
        pool = {v.youtube_id: v for v in extra_catalog}
        pool.update(by_id)
        for w in retry:
            found = extra_candidates.get(w.concept.slug, [])
            merged = candidates.get(w.concept.slug, []) + [c for c in found if c.youtube_id not in {x.youtube_id for x in candidates.get(w.concept.slug, [])}]
            candidates[w.concept.slug] = merged
            await deps.store.save_candidates(roadmap_id, w.id, merged)
        counts["post_judging_concepts_with_new_candidates"] = sum(1 for w in retry if extra_candidates.get(w.concept.slug))
        before = len(mapped_slugs)
        await funnel_ingest_map(retry, {w.concept.slug: extra_candidates.get(w.concept.slug, []) for w in retry}, pool)
        counts["post_judging_concepts_mapped"] = len(mapped_slugs) - before

    fetches = getattr(deps.transcripts, "fetch_log", [])        # the Supadata provider records which branch each fetch took
    totals["fetches_sync"] = sum(1 for e in fetches if e["path"] == "sync")
    totals["fetches_async"] = sum(1 for e in fetches if e["path"] == "async")
    counts.update(totals)
    counts.update(concepts_mapped=len(mapped_slugs), concepts_gap=len(work.concepts) - len(mapped_slugs),
                  units_used=await deps.ledger.used("youtube_units") - youtube_before,
                  credits_used=await deps.ledger.used("supadata_credits") - credits_before)
    return counts
