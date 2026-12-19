"""
test_ingest.py - the ingest pipeline with FixtureProvider, FakeEmbedder and MemoryStore (no network, no database).

Why: the cache rules are what protect the 100 credits. The key proof: running the same ingest twice makes zero
provider calls the second time.
"""
import asyncio

from app.ingestion.embedder import FakeEmbedder
from app.ingestion.ingest import MemoryStore, chapters_as_segments, ingest_videos
from app.ingestion.ledger import BudgetExceeded
from app.ingestion.transcripts import FixtureProvider, NoTranscript, ProviderBusy, ProviderFailed
from app.schemas.resources import Chapter, TranscriptSegment, VideoMeta


def video(vid, captions=True, chapters=0, duration=600):
    return VideoMeta(youtube_id=vid, title=vid, channel_id="UC", duration_s=duration, has_captions=captions,
                     chapters=[Chapter(title=f"part {i}", start_s=i * 100) for i in range(chapters)])


def transcript(minutes=5):
    return [TranscriptSegment(text=f"line {i} about retrieval.", start_s=i * 5.0, end_s=i * 5.0 + 5) for i in range(minutes * 12)]


def run(videos, store, provider, embedder=None):
    return asyncio.run(ingest_videos(videos, store, provider, embedder or FakeEmbedder()))


def test_fetches_chunks_embeds_and_saves():
    store, provider = MemoryStore(), FixtureProvider({"a": transcript()})
    stats = run([video("a")], store, provider)
    saved = store.saved["a"]
    assert (stats.transcripts_fetched, stats.provider_calls, stats.ready) == (1, 1, ["a"])
    assert saved["source"] == "supadata" and len(saved["chunks"]) == len(saved["vectors"]) >= 4


def test_second_run_makes_zero_provider_calls():
    store, provider = MemoryStore(), FixtureProvider({"a": transcript(), "b": transcript()})
    run([video("a"), video("b")], store, provider)
    provider.calls.clear()
    stats = run([video("a"), video("b")], store, provider)
    assert provider.calls == [] and stats.cache_hits == 2 and stats.ready == ["a", "b"]


def test_a_video_without_captions_is_remembered_and_never_asked_again():
    store, provider = MemoryStore(), FixtureProvider({})
    first = run([video("x")], store, provider)
    provider.calls.clear()
    second = run([video("x")], store, provider)
    assert first.no_transcript == 1 and second.known_without_transcript == 1 and provider.calls == []


def test_the_caption_flag_is_only_a_hint_an_unflagged_video_is_still_fetched():
    store, provider = MemoryStore(), FixtureProvider({"u": transcript()})
    stats = run([video("u", captions=False)], store, provider)
    assert provider.calls == ["u"] and stats.transcripts_fetched == 1 and store.saved["u"]["source"] == "supadata"


def test_chapters_are_used_only_after_the_provider_really_has_no_transcript_and_it_is_remembered():
    store, provider = MemoryStore(), FixtureProvider({})
    first = run([video("c", captions=False, chapters=4)], store, provider)
    assert provider.calls == ["c"] and first.no_transcript == 1 and first.chapters_fallback == 1 and first.low_confidence == ["c"]
    assert store.saved["c"]["source"] == "chapters"
    provider.calls.clear()
    second = run([video("c", captions=False, chapters=4)], store, provider)
    assert provider.calls == [] and second.cache_hits == 1                      # asked once, never again


def test_negative_cache_with_chapters_still_gets_the_chapter_fallback():
    store, provider = MemoryStore({"c": "none"}), FixtureProvider({})
    stats = run([video("c", chapters=3)], store, provider)
    assert provider.calls == [] and stats.low_confidence == ["c"]


def test_no_transcript_and_no_chapters_is_asked_once_then_remembered():
    store, provider = MemoryStore(), FixtureProvider({})
    first = run([video("n", captions=False)], store, provider)
    provider.calls.clear()
    second = run([video("n", captions=False)], store, provider)
    assert first.no_transcript == 1 and first.ready == [] and second.known_without_transcript == 1 and provider.calls == []


class Scripted:
    def __init__(self, outcomes):
        self.outcomes, self.calls = list(outcomes), []

    async def fetch(self, youtube_id):
        self.calls.append(youtube_id)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_budget_exhaustion_stops_but_keeps_finished_work():
    store = MemoryStore()
    stats = run([video("a"), video("b"), video("c")], store, Scripted([transcript(), BudgetExceeded("supadata_credits", 90, 1, 90)]))
    assert stats.stopped == "budget" and stats.ready == ["a"] and stats.provider_calls == 1 and "a" in store.saved


def test_rate_limit_stops_the_run():
    stats = run([video("a"), video("b")], MemoryStore(), Scripted([ProviderBusy("slow down")]))
    assert stats.stopped == "busy" and stats.provider_calls == 1


def test_two_failures_in_a_row_stop_but_one_failure_does_not():
    p = Scripted([ProviderFailed("x"), transcript(), ProviderFailed("y"), ProviderFailed("z"), transcript()])
    stats = run([video(v) for v in "abcde"], MemoryStore(), p)
    assert stats.stopped == "failures" and stats.failed == 3 and stats.ready == ["b"] and p.calls == ["a", "b", "c", "d"]


def test_chapters_as_segments_cover_the_video():
    segs = chapters_as_segments(video("c", chapters=3, duration=450))
    assert [(s.text, s.start_s, s.end_s) for s in segs] == [("part 0", 0, 100), ("part 1", 100, 200), ("part 2", 200, 450)]


# ---------------------------------------------------------------- a paid-for transcript is never lost or bought twice

class ExplodingEmbedder:
    """Fails like a crashed model or an out-of-memory error, AFTER the transcript has been fetched."""
    dimensions = 384

    async def embed(self, texts):
        raise RuntimeError("embedding failed")


def test_a_transcript_is_saved_the_moment_it_arrives_even_if_processing_fails_afterwards():
    import pytest
    store, provider = MemoryStore(), FixtureProvider({"a": transcript()})
    with pytest.raises(RuntimeError, match="embedding failed"):
        run([video("a")], store, provider, ExplodingEmbedder())
    assert provider.calls == ["a"]                                     # the credit was spent once
    assert store.raw["a"] == transcript()                              # ...and what it bought is saved (raw segments)
    assert store.state["a"] == "raw" and "a" not in store.saved        # saved but not finished: no chunks yet


def test_the_next_run_finishes_a_raw_video_without_calling_the_provider_again():
    import pytest
    store, provider = MemoryStore(), FixtureProvider({"a": transcript()})
    with pytest.raises(RuntimeError):
        run([video("a")], store, provider, ExplodingEmbedder())
    provider.calls.clear()
    stats = run([video("a")], store, provider)                         # embedder works now
    assert provider.calls == [] and stats.raw_recovered == 1 and stats.provider_calls == 0 and stats.ready == ["a"]
    assert store.state["a"] == "transcript" and len(store.saved["a"]["chunks"]) >= 4


def test_a_failure_while_chunking_also_keeps_the_raw_transcript(monkeypatch):
    import pytest
    from app.ingestion import ingest
    store, provider = MemoryStore(), FixtureProvider({"a": transcript()})
    monkeypatch.setattr(ingest, "chunk_transcript", lambda segments: (_ for _ in ()).throw(ValueError("chunker bug")))
    with pytest.raises(ValueError):
        run([video("a")], store, provider)
    assert store.raw["a"] and store.state["a"] == "raw"


def test_raw_is_saved_before_anything_else_happens_to_it():
    """Order of operations: provider.fetch -> save_raw -> chunk/embed -> save."""
    order = []

    class Spy(MemoryStore):
        async def save_raw(self, video, segments, source):
            order.append("save_raw")
            await super().save_raw(video, segments, source)

        async def save(self, video, segments, chunks, vectors, source):
            order.append("save")
            await super().save(video, segments, chunks, vectors, source)

    class SpyEmbedder(FakeEmbedder):
        async def embed(self, texts):
            order.append("embed")
            return await super().embed(texts)

    run([video("a")], Spy(), FixtureProvider({"a": transcript()}), SpyEmbedder())
    assert order == ["save_raw", "embed", "save"]


def test_a_raw_state_without_data_asks_the_provider_again_instead_of_crashing():
    store = MemoryStore({"a": "raw"})
    provider = FixtureProvider({"a": transcript()})
    stats = run([video("a")], store, provider)
    assert provider.calls == ["a"] and stats.transcripts_fetched == 1
