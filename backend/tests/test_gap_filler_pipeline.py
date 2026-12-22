"""
test_gap_filler_pipeline.py - fill_gaps: the fallback order for concepts with no video, with fakes (no network, no database, no LLM).

Order under test: cached library -> web articles -> YouTube search + transcript -> a labelled note. (The channel fallback
already ran inside resolve_module.) Each gap stops at the first stage that gives it something.
"""
import asyncio

import pytest

from app.ingestion.embedder import FakeEmbedder
from app.ingestion.ledger import BudgetExceeded, MemoryLedger
from app.ingestion.transcripts import FixtureProvider, ProviderFailed
from app.ingestion.websearch import LimitedSearch, SearchResult
from app.limits import get_limits
from app.agents import gap_filler as agent_module
from app.pipeline import resolver
from app.pipeline.credit_guard import Spent
from app.pipeline.gap_filler import GapDeps, fill_gaps
from app.pipeline.resolver import ConceptWork, Deps, ModuleWork
from app.schemas.fallback import FallbackItem
from app.schemas.mapping import ChunkVerdict
from tests.fakes_resolve import FakeYouTube, MemoryResolveStore
from tests.test_resolver import SEED, concept, transcript, video

HNSW = concept("rag.hnsw", "HNSW graph indexing", "graph based approximate nearest neighbour index")
IVF = concept("rag.ivf", "Inverted file index", "partitioning vectors into clusters")
SOURDOUGH = concept("rag.sourdough", "Sourdough baking", "fermenting flour and water for bread")


class FakeSearch:
    def __init__(self, results=None, fail=False):
        self.results, self.fail, self.queries = results if results is not None else [], fail, []

    async def search(self, query, max_results):
        self.queries.append(query)
        if self.fail:
            raise ProviderFailed("down")
        return self.results


def article_results():
    return [SearchResult(title="HNSW guide", url="https://blog.example/hnsw", snippet="graph index")]


def rig(concepts=(HNSW,), search=None, videos=(), ledger=None):
    work = ModuleWork(topics=["RAG"], preferred_channels=[], concepts=[ConceptWork(f"id-{c.slug}", c) for c in concepts])
    store = MemoryResolveStore(work)
    provider = FixtureProvider({v.youtube_id: transcript(f"{v.title} {v.description}. " * 3) for v in videos})
    ledger = ledger or MemoryLedger()
    base = Deps(store=store, youtube=FakeYouTube(list(videos)), transcripts=provider, embedder=FakeEmbedder(), ledger=ledger,
                provider="gemini", api_key="k", seeds=[SEED])
    deps = GapDeps(base, search=LimitedSearch(search, 6) if search else None)
    return deps, store, provider, ledger


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    calls = {"articles": 0, "notes": 0, "judge": 0}

    async def picker(concept, results, *, provider, api_key, max_items):
        calls["articles"] += 1
        return [FallbackItem(kind="article", title=r.title, url=r.url, summary="Our summary.") for r in results][:max_items]

    async def writer(concept, *, provider, api_key):
        calls["notes"] += 1
        return FallbackItem(kind="note", title="Written by StudyGraph", summary="A note.", source="studygraph")

    async def judge(concept, chunks, *, provider, api_key):
        calls["judge"] += 1
        good = "hnsw" in concept.slug
        return {c.chunk_id: ChunkVerdict(ref="", coverage=3 if good else 0, depth="working", clarity=3, summary="Explains HNSW." if good else "")
                for c in chunks}, "fake"

    monkeypatch.setattr(agent_module, "run_article_picker", picker)
    monkeypatch.setattr(agent_module, "run_note_writer", writer)
    monkeypatch.setattr(resolver, "judge_chunks", judge)
    return calls


def go(deps, **kw):
    return asyncio.run(fill_gaps(deps, roadmap_id="r", user_id="u", module_id="m", **kw))


def test_a_gap_gets_web_articles_first_and_costs_no_video_quota(fakes):
    search = FakeSearch(article_results())
    deps, store, provider, ledger = rig(search=search)
    counts = go(deps)
    assert store.fallback["id-rag.hnsw"][0].kind == "article" and counts["outcomes"] == {"rag.hnsw": "article"}
    assert provider.calls == [] and deps.resolve.youtube.calls == [] and fakes["notes"] == 0
    assert counts["gaps"] == 1 and counts["stage_article"] == 1 and "stage_note" not in counts or counts["stage_note"] == 0


def test_the_cached_library_is_tried_before_any_search(fakes):
    good = video("hnswv", "HNSW graph indexing", "graph based approximate nearest neighbour index hnsw")
    search = FakeSearch(article_results())
    deps, store, provider, _ = rig(search=search, videos=[good])
    # put the video's transcript in the shared cache first, as an earlier resolve of ANOTHER module would have
    from app.ingestion.ingest import ingest_videos
    asyncio.run(ingest_videos([good], store, provider, deps.resolve.embedder))
    provider.calls.clear()
    counts = go(deps)
    assert counts["outcomes"] == {"rag.hnsw": "library"} and store.segments["id-rag.hnsw"] and search.queries == [] and fakes["articles"] == 0


def test_without_articles_a_youtube_search_buys_one_transcript_and_maps_it(fakes):
    good = video("hnswv", "HNSW graph indexing", "graph based approximate nearest neighbour index hnsw")
    search = FakeSearch([])                                              # the web has nothing
    deps, store, provider, ledger = rig(search=search, videos=[good])
    counts = go(deps)
    assert counts["outcomes"] == {"rag.hnsw": "youtube_search"} and store.segments["id-rag.hnsw"][0].youtube_id == "hnswv"
    assert provider.calls == ["hnswv"] and counts["youtube_searches"] == 1
    assert asyncio.run(ledger.used("youtube_searches")) == 1               # counted in the ledger
    assert "id-rag.hnsw" not in store.fallback


def test_a_failed_search_stage_ends_in_a_labelled_note(fakes):
    deps, store, provider, ledger = rig(concepts=(SOURDOUGH,), search=FakeSearch(fail=True), videos=[video("v", "Cooking pasta", "boiling water")])
    counts = go(deps)
    item = store.fallback["id-rag.sourdough"][0]
    assert item.kind == "note" and item.source == "studygraph" and counts["outcomes"] == {"rag.sourdough": "note"}
    assert counts["web_search_failed"] == 1


def test_the_youtube_search_cap_per_run_is_three_and_the_rest_fall_to_notes(fakes):
    many = (HNSW, IVF, SOURDOUGH, concept("rag.a", "Alpha topic", "alpha"), concept("rag.b", "Beta topic", "beta"))
    deps, store, provider, ledger = rig(concepts=many, search=FakeSearch([]), videos=[video("v", "Cooking pasta", "boiling water")])
    counts = go(deps)
    assert counts["youtube_searches"] == get_limits().youtube.search_fallback_per_roadmap == 3
    assert counts["stage_note"] >= 2 and set(counts["outcomes"].values()) <= {"note", "youtube_search"}


def test_the_transcript_cap_per_run_limits_credits(fakes):
    names = ["alpha", "beta", "gamma"]
    vids = [video(f"v{n}", f"{n} hnsw explained", f"{n} hnsw {n} {n}") for n in names]          # each concept matches its OWN video best
    many = tuple(concept(f"rag.hnsw.{n}", f"{n} hnsw", f"{n} hnsw {n} {n}") for n in names)
    deps, store, provider, _ = rig(concepts=many, search=FakeSearch([]), videos=vids)
    go(deps)
    assert len(provider.calls) == get_limits().gap_fill.transcripts_per_run == 2                  # three searches, but only two credits
    assert sorted(provider.calls) == ["valpha", "vbeta"]


def test_an_exhausted_daily_youtube_search_cap_falls_through_to_the_note(fakes):
    ledger = MemoryLedger()
    asyncio.run(ledger.spend("youtube_searches", 30))
    deps, store, provider, _ = rig(search=FakeSearch([]), videos=[video("v", "HNSW graph indexing", "hnsw")], ledger=ledger)
    counts = go(deps)
    assert counts["outcomes"] == {"rag.hnsw": "note"} and deps.resolve.youtube.calls == [] and counts["youtube_search_stopped"] == 1


def test_no_search_key_skips_the_web_stage_but_still_finishes(fakes):
    deps, store, provider, _ = rig(search=None, videos=[])
    counts = go(deps)
    assert counts["outcomes"] == {"rag.hnsw": "note"} and counts["web_search_unavailable"] == 1


def test_concepts_that_already_have_a_fallback_are_left_alone_unless_refilled(fakes):
    deps, store, provider, _ = rig(search=FakeSearch(article_results()))
    go(deps)
    searches_before = len(deps.search._inner.queries)
    counts = go(deps)
    assert counts["gaps"] == 0 and len(deps.search._inner.queries) == searches_before
    counts = go(deps, refill=True)
    assert counts["gaps"] == 1


def test_only_the_asked_concepts_are_filled(fakes):
    deps, store, provider, _ = rig(concepts=(HNSW, IVF), search=FakeSearch(article_results()))
    counts = go(deps, only_concept_ids={"id-rag.ivf"})
    assert counts["outcomes"] == {"rag.ivf": "article"} and "id-rag.hnsw" not in store.fallback


def test_zero_budget_refuses_before_any_llm_call(fakes, monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "1")
    deps, store, provider, _ = rig(search=FakeSearch(article_results()))
    with pytest.raises(BudgetExceeded):
        go(deps)
    assert fakes["articles"] == 0 and fakes["notes"] == 0


def test_stages_are_reported_in_order(fakes):
    deps, store, provider, _ = rig(search=FakeSearch(article_results()))
    seen = []

    async def on_stage(name):
        seen.append(name)

    go(deps, on_stage=on_stage)
    assert seen == ["library", "articles"]


def test_the_youtube_search_is_skipped_when_no_supadata_credit_is_left_so_no_units_are_wasted(fakes, monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "supadata")                   # credits blocked, everything else allowed
    good = video("hnswv", "HNSW graph indexing", "hnsw")
    deps, store, provider, ledger = rig(search=FakeSearch([]), videos=[good])
    counts = go(deps)
    assert deps.resolve.youtube.calls == [] and counts["youtube_search_skipped_no_credits"] == 1 and asyncio.run(ledger.used("youtube_searches")) == 0
    assert counts["outcomes"] == {"rag.hnsw": "note"}


def test_the_roadmap_credit_cap_stops_the_youtube_search_stage(fakes):
    good = video("hnswv", "HNSW graph indexing", "hnsw")
    deps, store, provider, ledger = rig(search=FakeSearch([]), videos=[good])

    async def all_spent(module_id):
        return Spent(12, 0)
    deps.resolve.spent = all_spent
    counts = go(deps)
    assert deps.resolve.youtube.calls == [] and counts["youtube_search_skipped_no_credits"] == 1 and counts["outcomes"] == {"rag.hnsw": "note"}


# ---------------------------------------------------------------- video_only mode (review loop's retry of article-only gaps)

def with_article(store, cid="id-rag.hnsw"):
    store.fallback[cid] = [FallbackItem(kind="article", title="HNSW guide", url="https://blog.example/hnsw", summary="Our summary.")]


def test_video_only_finds_a_video_for_an_article_only_concept_and_makes_no_web_search_and_no_note(fakes):
    good = video("hnswv", "HNSW graph indexing", "graph based approximate nearest neighbour index hnsw")
    search = FakeSearch(article_results())
    deps, store, provider, ledger = rig(search=search, videos=[good])
    with_article(store)
    counts = go(deps, only_concept_ids={"id-rag.hnsw"}, video_only=True)
    assert counts["outcomes"] == {"rag.hnsw": "youtube_search"} and search.queries == [] and fakes["notes"] == 0 and fakes["articles"] == 0
    assert store.segments["id-rag.hnsw"] and "id-rag.hnsw" not in store.fallback            # the video replaced the article


def test_video_only_keeps_the_article_when_no_video_is_found(fakes):
    deps, store, provider, ledger = rig(concepts=(SOURDOUGH,), search=FakeSearch(article_results()), videos=[video("v", "Cooking pasta", "boiling water")])
    with_article(store, "id-rag.sourdough")
    counts = go(deps, only_concept_ids={"id-rag.sourdough"}, video_only=True)
    assert counts["outcomes"] == {} and store.fallback["id-rag.sourdough"][0].kind == "article" and fakes["notes"] == 0
    assert counts["youtube_searches"] == 1                                    # it did try


def test_video_only_without_credits_changes_nothing_and_spends_nothing(fakes, monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "supadata")
    deps, store, provider, ledger = rig(search=FakeSearch(article_results()), videos=[video("hnswv", "HNSW graph indexing", "hnsw")])
    with_article(store)
    counts = go(deps, only_concept_ids={"id-rag.hnsw"}, video_only=True)
    assert deps.resolve.youtube.calls == [] and store.fallback["id-rag.hnsw"][0].kind == "article" and counts["youtube_search_skipped_no_credits"] == 1
