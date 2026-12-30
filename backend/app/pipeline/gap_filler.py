"""Fill missing concepts with sources and study notes."""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.agents import gap_filler as agent
from app.agents.channel_scout import concept_query
from app.ingestion.ingest import ingest_videos
from app.ingestion.ledger import BudgetExceeded, buying_for, cap_for, zero_budget
from app.ingestion.transcripts import ProviderFailed
from app.ingestion.websearch import WebSearchProvider
from app.ingestion.youtube import YouTubeError
from app.limits import get_limits
from app.llm.gateway import LLMError
from app.pipeline import resolver
from app.pipeline.credit_guard import share_left
from app.pipeline.resolver import ConceptWork, Deps
from app.schemas.resources import VideoMeta

log = logging.getLogger("studygraph.gaps")


@dataclass
class GapDeps:
    resolve: Deps
    search: WebSearchProvider | None = None    # Without a search key, skip the article stage.


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = (sum(x * x for x in a) ** 0.5) * (sum(y * y for y in b) ** 0.5)
    return dot / norm if norm else 0.0


async def fill_gaps(deps: GapDeps, *, roadmap_id: str, user_id: str, module_id: str, refill: bool = False,
                    only_concept_ids: set[str] | None = None, video_only: bool = False,
                    on_stage: Callable[[str], Awaitable[None]] | None = None) -> dict[str, Any]:
    async def stage(name: str) -> None:
        if on_stage:
            await on_stage(name)

    limits = get_limits()
    base = deps.resolve
    work = await base.store.load_work(roadmap_id, user_id, module_id)
    if work is None:
        raise resolver.ResolveError("not_found", "That module does not exist in this roadmap.")
    wanted = await base.store.gap_concept_ids(roadmap_id, module_id, refill or video_only)
    if only_concept_ids is not None:
        wanted &= only_concept_ids
    gaps: list[ConceptWork] = [w for w in work.concepts if w.id in wanted]
    counts: dict[str, Any] = {"gaps": len(gaps), "outcomes": {}}
    if not gaps:
        return counts
    if zero_budget():                              # These stages call the LLM; refuse them in no-spend runs.
        raise BudgetExceeded("llm_gap_filler_calls", 0, len(gaps), 0)
    youtube_before = await base.ledger.used("youtube_units")
    credits_before = await base.ledger.used("supadata_credits")
    web_before = await base.ledger.used("web_searches")
    outcomes: dict[str, str] = counts["outcomes"]
    topic = work.topics[0] if work.topics else ""

    def bump(key: str) -> None:
        counts[key] = counts.get(key, 0) + 1

    def left() -> list[ConceptWork]:
        return [w for w in gaps if w.concept.slug not in outcomes]

    await stage("library")
    mapped = await resolver.map_concepts(base, roadmap_id, gaps, set(), counts, {"judge_calls": 0}, save_empty=not video_only)
    for w in gaps:
        if w.concept.slug in mapped:
            outcomes[w.concept.slug] = "library"
            bump("stage_library")

    if left() and not video_only:
        await stage("articles")
    if video_only:
        pass
    elif left() and deps.search is None:
        counts["web_search_unavailable"] = 1
    elif left():
        for w in left():
            query = f"{w.concept.title} {topic} explained tutorial".strip()
            try:
                results = await deps.search.search(query, limits.web_search.results_per_search)  # type: ignore[union-attr]
                items = await agent.run_article_picker(w.concept, results, provider=base.provider, api_key=base.api_key,
                                                       max_items=limits.gap_fill.articles_per_concept)
            except BudgetExceeded as err:
                counts["web_search_stopped"] = 1
                log.info("web search stopped for this run: %s", err)
                break
            except ProviderFailed as err:
                bump("web_search_failed")
                log.warning("web search failed for %s: %s", w.concept.slug, err)
                continue
            except (LLMError, ValueError) as err:
                bump("article_picker_failed")
                log.warning("article picker failed for %s: %s", w.concept.slug, err)
                continue
            if items:
                await base.store.save_fallback(roadmap_id, w.id, items)
                outcomes[w.concept.slug] = "article"
                bump("stage_article")

    searches = 0
    credits_left = limits.gap_fill.transcripts_per_run
    if base.spent is not None:            # Use the resolver’s module credit share.
        credits_left = min(credits_left, share_left(await base.store.load_plans(roadmap_id, user_id), module_id, await base.spent(module_id)))
    cap, _ = cap_for("supadata_credits", limits)
    if left() and (credits_left <= 0 or cap - await base.ledger.used("supadata_credits") <= 0):         # Do not spend credits when a search has no transcript.
        counts["youtube_search_skipped_no_credits"] = 1
        credits_left = 0
    if left() and credits_left > 0:
        await stage("youtube_search")
    for w in left():
        if searches >= limits.youtube.search_fallback_per_roadmap or credits_left <= 0:
            break
        try:
            await base.ledger.spend("youtube_searches", 1)                 # The client enforces the daily cap and counts units.
        except BudgetExceeded:
            counts["youtube_search_stopped"] = 1
            break
        searches += 1
        try:
            ids = await base.youtube.search_video_ids(f"{w.concept.title} {topic} explained", limits.gap_fill.youtube_results)  # type: ignore[attr-defined]
            found = [v for v in await base.youtube.video_details(ids) if v.duration_s <= limits.gap_fill.max_video_minutes * 60]
        except (BudgetExceeded, YouTubeError) as err:
            counts["youtube_search_stopped" if isinstance(err, BudgetExceeded) else "youtube_search_failed"] = 1
            await base.ledger.refund("youtube_searches", 1)
            log.warning("youtube search failed for %s: %s", w.concept.slug, err)
            if isinstance(err, BudgetExceeded):
                break
            continue
        if not found:
            continue
        qvec, *vecs = await base.embedder.embed([concept_query(w.concept)] + [f"{v.title}. {v.description[:500]}" for v in found])
        best: VideoMeta = max(zip(found, vecs), key=lambda pair: _cosine(qvec, pair[1]))[0]
        with buying_for(module_id):
            stats = await ingest_videos([best], base.store, base.transcripts, base.embedder)
        credits_left -= stats.provider_calls
        counts["transcripts_fetched"] = counts.get("transcripts_fetched", 0) + stats.transcripts_fetched
        newly = await resolver.map_concepts(base, roadmap_id, [w], set(), counts, {"judge_calls": 0}, save_empty=not video_only)
        if w.concept.slug in newly:
            outcomes[w.concept.slug] = "youtube_search"
            bump("stage_youtube_search")
    counts["youtube_searches"] = searches

    if left() and not video_only:
        await stage("notes")
    for w in ([] if video_only else left()):
        try:
            note = await agent.run_note_writer(w.concept, provider=base.provider, api_key=base.api_key)
        except (LLMError, ValueError) as err:
            bump("note_failed")
            log.warning("note writer failed for %s: %s", w.concept.slug, err)
            continue
        await base.store.save_fallback(roadmap_id, w.id, [note])
        outcomes[w.concept.slug] = "note"
        bump("stage_note")

    counts.update(units_used=await base.ledger.used("youtube_units") - youtube_before,
                  credits_used=await base.ledger.used("supadata_credits") - credits_before,
                  web_credits_used=await base.ledger.used("web_searches") - web_before)
    return counts
