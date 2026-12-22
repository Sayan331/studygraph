"""
test_resolver.py - the resolve_module pipeline end to end with fakes (no network, no database, no LLM).

Proves: segments are saved with the right video and times, gaps are flagged, the second run costs nothing
(no provider calls, no judge calls), the per-user daily transcript budget is honoured, and no transcript text
ends up in the saved segments.
"""
import asyncio
import json

import pytest

from app.ingestion.channels import SeedChannel
from app.ingestion.embedder import FakeEmbedder
from app.ingestion.ledger import MemoryLedger
from app.ingestion.transcripts import FixtureProvider
from app.pipeline import resolver
from app.pipeline.credit_guard import Spent
from app.pipeline.resolver import ConceptWork, Deps, ModuleWork, ResolveError, resolve_module
from app.schemas.graph import Concept
from app.schemas.mapping import ChunkVerdict
from app.schemas.resources import TranscriptSegment, VideoMeta
from tests.fakes_resolve import FakeYouTube, MemoryResolveStore

SEED = SeedChannel(name="Chan", handle="@chan", channel_id="UCaaa", title="Chan", uploads_playlist_id="UUaaa", domains=["rag"])


def concept(slug, title, desc, level="core"):
    return Concept(slug=slug, title=title, module="rag", level=level, description=desc, why_it_matters="x", relates_to_summary="y",
                   key_terms=title.lower().split(), est_minutes=20)


CHUNKING = concept("rag.chunking", "Text chunking", "splitting documents into chunks for retrieval")
SOURDOUGH = concept("rag.sourdough", "Sourdough baking", "fermenting flour and water for bread")


def video(vid, title, desc):
    return VideoMeta(youtube_id=vid, title=title, description=desc, channel_id="UCaaa", duration_s=900, has_captions=True)


def transcript(sentence):
    return [TranscriptSegment(text=sentence, start_s=i * 10.0, end_s=i * 10.0 + 10) for i in range(14)]


def rig(concepts=(CHUNKING, SOURDOUGH), today=0):
    work = ModuleWork(topics=["RAG"], preferred_channels=[], concepts=[ConceptWork(f"id-{c.slug}", c) for c in concepts])
    store = MemoryResolveStore(work, today)
    videos = [video("good", "Text chunking for retrieval", "splitting documents into chunks for retrieval, text chunking"),
              video("other", "Cooking pasta", "boiling water and salt")]
    provider = FixtureProvider({"good": transcript("we are splitting documents into chunks for retrieval and text chunking works like this."),
                                "other": transcript("boiling water and salt for pasta.")})
    deps = Deps(store=store, youtube=FakeYouTube(videos), transcripts=provider, embedder=FakeEmbedder(), ledger=MemoryLedger(),
                provider="gemini", api_key="k", seeds=[SEED])
    return deps, store, provider


@pytest.fixture
def judge(monkeypatch):
    calls = []

    async def fake_judge(concept, chunks, *, provider, api_key):
        calls.append((concept.slug, [c.chunk_id for c in chunks]))
        # like a real judge: only the chunking concept is taught by chunks that talk about chunking
        teaches = concept.slug == "rag.chunking"
        return {c.chunk_id: ChunkVerdict(ref="", coverage=3 if teaches and "chunk" in c.text else 0, depth="working", clarity=3,
                                         summary="Explains how documents are split." if teaches and "chunk" in c.text else "")
                for c in chunks}, "fake-model"
    monkeypatch.setattr(resolver, "judge_chunks", fake_judge)
    return calls


def run(deps, **kw):
    return asyncio.run(resolve_module(deps, roadmap_id="r", user_id="u", module_id="m", **kw))


def test_resolves_a_module_saves_segments_and_flags_the_gap(judge):
    deps, store, provider = rig()
    stages = []

    async def on_stage(name):
        stages.append(name)

    counts = run(deps, on_stage=on_stage)
    assert stages == ["scouting", "mapping", "ingesting", "mapping", "mapping"]       # library first, then buy, then look again
    assert provider.calls == ["good"]                                           # only the relevant video cost a credit
    segs = store.segments["id-rag.chunking"]
    assert segs and segs[0].youtube_id == "good" and 0 <= segs[0].start_s < segs[0].end_s <= 140
    assert store.segments["id-rag.sourdough"] == []                             # nothing taught it: a gap
    assert (counts["concepts_mapped"], counts["concepts_gap"], counts["transcripts_fetched"], counts["videos_considered"]) == (1, 1, 1, 1)
    assert counts["units_used"] == 0 and counts["credits_used"] == 0            # fakes bypass the ledger: delta must still be computed
    assert store.candidates["id-rag.chunking"][0].youtube_id == "good"


def test_saved_segments_carry_no_transcript_text(judge):
    deps, store, _ = rig()
    run(deps)
    blob = json.dumps([s.model_dump() for s in store.segments["id-rag.chunking"]])
    assert "splitting documents into chunks for retrieval and text chunking works" not in blob


def test_second_run_makes_no_provider_calls_and_no_judge_calls(judge):
    deps, store, provider = rig()
    run(deps)
    first_judge_calls = len(judge)
    provider.calls.clear()
    counts = run(deps)
    assert provider.calls == [] and len(judge) == first_judge_calls
    assert counts["cache_hits"] == 1 and counts["transcripts_fetched"] == 0 and counts["judge_calls"] == 0
    assert store.segments["id-rag.chunking"]


def test_a_user_who_used_their_daily_transcripts_gets_no_new_fetches(judge):
    deps, store, provider = rig(today=10)
    counts = run(deps)
    assert provider.calls == [] and counts["transcript_budget"] == 0 and counts["concepts_gap"] == 2


def test_missing_module_and_empty_module_are_clear_errors(judge):
    deps, store, _ = rig()
    store.work = None
    with pytest.raises(ResolveError) as info:
        run(deps)
    assert info.value.kind == "not_found"
    store.work = ModuleWork(topics=["RAG"], preferred_channels=[], concepts=[])
    with pytest.raises(ResolveError):
        run(deps)


def test_unmatched_preferred_channel_is_counted_not_fatal(judge):
    deps, store, _ = rig()
    store.work.preferred_channels = ["Some Unknown Channel"]
    assert run(deps)["preferred_unmatched"] == 1


def test_warm_run_reads_the_catalogue_from_the_database_and_calls_youtube_zero_times(judge):
    deps, store, _ = rig()
    run(deps)
    assert deps.youtube.calls                                   # the first run listed the channel
    deps.youtube.calls.clear()
    counts = run(deps)
    assert deps.youtube.calls == [] and counts["channels_from_cache"] == 1 and counts["concepts_mapped"] == 1


SECOND = SeedChannel(name="Broad", handle="@broad", channel_id="UCbbb", title="Broad", uploads_playlist_id="UUbbb", domains=["ai-ml"])


def test_concepts_nothing_matched_in_the_rag_channels_look_in_the_ai_ml_channels(judge):
    deps, store, provider = rig()
    deps.seeds = [SEED, SECOND]
    broad = VideoMeta(youtube_id="broadvid", title="Sourdough baking", description="fermenting flour and water for bread, sourdough baking",
                      channel_id="UCbbb", duration_s=900, has_captions=True)
    deps.youtube.videos.append(broad)
    provider.transcripts["broadvid"] = transcript("sourdough baking needs flour and water fermenting for bread.")
    counts = run(deps)
    assert counts["fallback_concepts"] == 1 and counts["fallback_concepts_matched"] == 1
    assert ("uploads", "UUbbb") in deps.youtube.calls
    assert [c.youtube_id for c in store.candidates["id-rag.sourdough"]] == ["broadvid"]
    assert [c.youtube_id for c in store.candidates["id-rag.chunking"]] == ["good"]       # tier 1 result untouched


def test_no_second_tier_lookup_when_every_concept_matched_in_the_first_tier(judge):
    deps, store, _ = rig(concepts=(CHUNKING,))
    deps.seeds = [SEED, SECOND]
    counts = run(deps)
    assert "fallback_concepts" not in counts and ("uploads", "UUbbb") not in deps.youtube.calls


def test_zero_budget_run_refuses_judge_calls(judge, monkeypatch):
    """Fakes bypass the ledger, so only the judge refusal is visible here; YouTube and Supadata refusals are in test_ledger.py."""
    from app.ingestion.ledger import BudgetExceeded
    deps, store, provider = rig()
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "1")
    with pytest.raises(BudgetExceeded, match="llm_judge_calls"):
        run(deps)
    assert judge == []                                             # the judge was never called


def test_zero_budget_warm_run_passes_when_everything_is_cached(judge, monkeypatch):
    deps, store, provider = rig()
    run(deps)                                                      # cold run, normal budget
    deps.youtube.calls.clear()
    provider.calls.clear()
    judge.clear()
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "1")
    counts = run(deps)                                             # warm run: must need nothing
    assert deps.youtube.calls == [] and provider.calls == [] and judge == [] and counts["concepts_mapped"] == 1


def test_an_unflagged_video_is_asked_for_a_transcript_and_a_real_no_becomes_chapters(judge):
    from app.schemas.resources import Chapter
    deps, store, provider = rig()
    chap = VideoMeta(youtube_id="chap", title="Sourdough baking", description="fermenting flour and water for bread, sourdough baking",
                     channel_id="UCaaa", duration_s=900, has_captions=False, chapters=[Chapter(title=t, start_s=i * 200) for i, t in enumerate(["intro", "chunking", "outro"])])
    deps.youtube.videos.append(chap)
    counts = run(deps)
    assert provider.calls == ["good", "chap"]                                   # the flag did not stop the question
    assert counts["no_transcript"] == 1 and counts["chapters_fallback"] == 1 and store.saved["chap"]["source"] == "chapters"


def test_an_unflagged_video_with_a_real_transcript_teaches_the_concept(judge):
    deps, store, provider = rig()
    deps.youtube.videos[0] = deps.youtube.videos[0].model_copy(update={"has_captions": False})     # YouTube says no captions; Supadata has them
    counts = run(deps)
    assert counts["transcripts_fetched"] == 1 and store.segments["id-rag.chunking"][0].youtube_id == "good"


def test_a_gap_after_judging_looks_in_the_ai_ml_channels_once(monkeypatch):
    """A first-tier candidate passes the similarity floor but the judge finds it does not teach the concept: only then the broader
    channels are listed, their best video is ingested, and the concept is mapped."""
    async def judge_by_word(concept, chunks, *, provider, api_key):
        return {c.chunk_id: ChunkVerdict(ref="", coverage=3 if "fermenting" in c.text else 0, depth="working", clarity=3,
                                         summary="Explains fermentation." if "fermenting" in c.text else "") for c in chunks}, "m"
    monkeypatch.setattr(resolver, "judge_chunks", judge_by_word)
    deps, store, provider = rig(concepts=(SOURDOUGH,))
    deps.seeds = [SEED, SECOND]
    deps.youtube.videos[:] = [
        video("decoy", "Sourdough baking", "fermenting flour and water for bread, sourdough baking"),               # looks right, teaches nothing
        VideoMeta(youtube_id="broadvid", title="Sourdough baking explained", description="fermenting flour and water for bread, sourdough baking",
                  channel_id="UCbbb", duration_s=900, has_captions=True)]
    provider.transcripts.clear()
    provider.transcripts.update({"decoy": transcript("we only mention baking and bread in passing here."),
                                 "broadvid": transcript("sourdough baking needs fermenting of flour and water overnight.")})
    counts = run(deps)
    assert "fallback_concepts" not in counts                                    # it HAD a candidate, so the pre-judging tier did not run
    assert counts["post_judging_concepts"] == 1 and counts["post_judging_concepts_mapped"] == 1 and ("uploads", "UUbbb") in deps.youtube.calls
    assert provider.calls == ["decoy", "broadvid"] and store.segments["id-rag.sourdough"][0].youtube_id == "broadvid"
    assert counts["concepts_mapped"] == 1 and counts["concepts_gap"] == 0


def test_no_post_judging_lookup_when_the_concept_already_tried_the_second_tier(judge):
    deps, store, provider = rig()
    deps.seeds = [SEED, SECOND]
    run(deps)                                                    # sourdough has no candidate -> pre-judging tier-2 pass
    assert "post_judging_concepts" not in run(deps)


def test_a_video_paid_for_earlier_but_never_finished_is_completed_without_a_new_credit(judge):
    deps, store, provider = rig()
    store.state["good"] = "raw"
    store.raw["good"] = transcript("we are splitting documents into chunks for retrieval and text chunking works like this.")
    counts = run(deps)
    assert provider.calls == [] and counts["transcripts_fetched"] == 0 and store.segments["id-rag.chunking"][0].youtube_id == "good"


# ---------------------------------------------------------------- mapping searches ALL cached transcripts

def _prefill(store, vid, sentence):
    """A transcript paid for in an EARLIER run: saved in the store, but not a candidate of this run."""
    from app.ingestion.ingest import ingest_videos
    asyncio.run(ingest_videos([video(vid, "Unrelated title", "nothing about the topic")], store, FixtureProvider({vid: transcript(sentence)}), FakeEmbedder()))


def test_a_cached_video_not_selected_in_this_run_still_competes_for_the_concept(judge):
    deps, store, provider = rig(concepts=(CHUNKING,))
    deps.youtube.videos[:] = [video("good", "Text chunking for retrieval", "splitting documents into chunks for retrieval, text chunking")]
    _prefill(store, "old", "text chunking splits documents into chunks for retrieval and chunking is key.")
    run(deps)
    assert "old" not in provider.calls                                           # it was not bought again or selected by the funnel
    assert "old" in {s.youtube_id for s in store.segments["id-rag.chunking"]}    # ...but its chunks took part in mapping and won


def test_the_judge_cap_limits_new_chunks_per_concept_and_cached_verdicts_are_free(judge, monkeypatch):
    deps, store, provider = rig(concepts=(CHUNKING,))
    base = resolver.get_limits()
    capped = base.model_copy(update={"mapper": base.mapper.model_copy(update={"max_chunks_to_judge": 1})})
    monkeypatch.setattr(resolver, "get_limits", lambda: capped)
    _prefill(store, "old", "text chunking splits documents into chunks. more text about chunking documents for retrieval.")
    first = run(deps)
    judged_first = [cid for _, ids in judge for cid in ids]
    assert len(judged_first) == 1 and first["chunks_over_judge_cap"] >= 1        # only the single best new chunk reached the judge
    run(deps)
    judged_all = [cid for _, ids in judge for cid in ids]
    assert len(judged_all) == len(set(judged_all))                               # a verdict is cached per (concept, chunk): never judged twice


def test_diversify_keeps_the_best_chunks_but_at_most_n_per_video():
    from app.pipeline.resolver import RetrievedChunk, diversify
    chunks = [RetrievedChunk(i, "long", "c", i, i + 1, "t", 0.9 - i * 0.01, False) for i in range(10)] + \
             [RetrievedChunk(100, "short", "c", 0, 1, "t", 0.5, False)]
    kept = diversify(chunks, per_video=3, limit=5)
    assert [c.youtube_id for c in kept] == ["long", "long", "long", "short"]      # the weaker video still gets in; 'long' is capped at 3
    assert diversify(chunks, per_video=3, limit=2) == kept[:2]                    # the overall limit holds, best first


def test_a_long_video_cannot_crowd_a_shorter_cached_video_out_of_mapping(judge, monkeypatch):
    deps, store, provider = rig(concepts=(CHUNKING,))
    base = resolver.get_limits()
    tight = base.model_copy(update={"mapper": base.mapper.model_copy(update={"retrieve_top_chunks": 3, "max_chunks_per_video": 2, "candidate_pool": 400})})
    monkeypatch.setattr(resolver, "get_limits", lambda: tight)
    deps.youtube.videos[:] = [video("good", "Text chunking for retrieval", "splitting documents into chunks for retrieval, text chunking")]
    provider.transcripts["good"] = [TranscriptSegment(text="text chunking splits documents into chunks for retrieval.", start_s=i * 10.0, end_s=i * 10.0 + 10)
                                    for i in range(240)]          # a 40-minute, very relevant video: dozens of chunks
    _prefill(store, "short", "a quick note on chunking, then pasta water and salt and boiling and more cooking talk.")
    run(deps)
    assert "short" in {s.youtube_id for s in store.segments["id-rag.chunking"]}      # without the per-video cap the long video fills all 3 slots


def test_job_counts_say_how_many_fetches_were_sync_and_async(judge):
    deps, store, provider = rig()
    provider.fetch_log = [{"video": "a", "path": "sync"}, {"video": "b", "path": "async"}, {"video": "c", "path": "async"}]
    counts = run(deps)
    assert counts["fetches_sync"] == 1 and counts["fetches_async"] == 2
    deps2, _, _ = rig()                                           # a provider without a log (fixtures, fakes): zero, not a crash
    assert run(deps2)["fetches_sync"] == 0


# ---------------------------------------------------------------- per-roadmap credit cap

def test_the_roadmap_credit_cap_limits_how_many_transcripts_a_resolve_may_buy(judge):
    deps, store, provider = rig()

    async def all_spent(module_id):
        return Spent(12, 0)
    deps.spent = all_spent
    counts = run(deps)
    assert provider.calls == [] and counts["transcript_budget"] == 0 and counts["transcripts_fetched"] == 0


def test_a_cap_with_room_does_not_change_anything(judge):
    deps, store, provider = rig()

    async def some_spent(module_id):
        return Spent(7, 0)
    deps.spent = some_spent
    counts = run(deps)
    assert provider.calls == ["good"] and counts["transcript_budget"] == 5
