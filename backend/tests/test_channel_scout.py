"""
test_channel_scout.py - candidate selection with the fake embedder (no network, no model).

The fake embedder makes texts that share words close together, so the tests control "meaning" through words.
"""
import asyncio

from app.agents.channel_scout import catalog_text, concept_query, is_usable, scout
from app.ingestion.embedder import FakeEmbedder
from app.limits import ScoutLimits
from app.schemas.graph import Concept
from app.schemas.resources import Chapter, VideoMeta

LIM = ScoutLimits(top_k_per_concept=2, min_similarity=0.5)


def concept(slug="rag.chunking", title="Text chunking", desc="splitting documents into chunks for retrieval", terms=("chunk size", "overlap")):
    return Concept(slug=slug, title=title, module="rag", level="core", description=desc, why_it_matters="x",
                   relates_to_summary="y", key_terms=list(terms), est_minutes=20)


def video(vid, title, desc="", channel="UCother", captions=True, chapters=()):
    return VideoMeta(youtube_id=vid, title=title, description=desc, channel_id=channel, duration_s=900, has_captions=captions,
                     chapters=[Chapter(title=t, start_s=i * 60) for i, t in enumerate(chapters)])


def run(*a, **k):
    return asyncio.run(scout(*a, **k))


def test_picks_the_video_about_the_concept_and_ignores_unrelated_ones():
    catalog = [video("good", "Text chunking for retrieval", "splitting documents into chunks, chunk size and overlap"),
               video("bad", "Sourdough bread baking", "flour water salt and patience")]
    result, _ = run([concept()], catalog, FakeEmbedder(), limits=LIM)
    assert [c.youtube_id for c in result["rag.chunking"]] == ["good"]


def test_preferred_channels_rank_first_even_with_a_lower_similarity():
    catalog = [video("generic", "Text chunking for retrieval", "splitting documents into chunks chunk size overlap", channel="UCa"),
               video("liked", "Chunking documents", "splitting documents into chunks", channel="UCfav")]
    result, _ = run([concept()], catalog, FakeEmbedder(), preferred_channel_ids={"UCfav"}, limits=LIM)
    ids = [c.youtube_id for c in result["rag.chunking"]]
    assert ids[0] == "liked" and result["rag.chunking"][0].preferred and ids == ["liked", "generic"]


def test_keeps_at_most_top_k():
    catalog = [video(f"v{i}", "Text chunking for retrieval", f"splitting documents into chunks part {i}") for i in range(5)]
    assert len(run([concept()], catalog, FakeEmbedder(), limits=LIM)[0]["rag.chunking"]) == 2


def test_videos_without_captions_or_chapters_are_skipped_but_chapters_alone_are_enough():
    nocap = video("nocap", "Text chunking for retrieval", "splitting documents into chunks", captions=False)
    chap = video("chap", "Text chunking for retrieval", "splitting documents into chunks", captions=False, chapters=("a", "b", "c"))
    assert not is_usable(nocap) and is_usable(chap)
    result, vectors = run([concept()], [nocap, chap], FakeEmbedder(), limits=LIM)
    assert [c.youtube_id for c in result["rag.chunking"]] == ["chap"] and set(vectors) == {"chap"}


def test_known_vectors_are_not_embedded_again():
    fake = FakeEmbedder()
    catalog = [video("a", "Text chunking for retrieval", "splitting documents into chunks")]
    _, vectors = run([concept()], catalog, fake, limits=LIM)
    fake2 = FakeEmbedder()
    result, _ = run([concept()], catalog, fake2, known_vectors=vectors, limits=LIM)
    assert result["rag.chunking"] and fake2.calls == 1            # only the concept query was embedded


def test_no_concepts_or_empty_catalog_is_fine():
    assert run([], [video("a", "t")], FakeEmbedder(), limits=LIM)[0] == {}
    assert run([concept()], [], FakeEmbedder(), limits=LIM)[0] == {"rag.chunking": []}


def test_texts_use_title_description_chapters_and_never_the_bare_concept_name():
    v = video("a", "Title", "line one\nline two", chapters=("Intro", "Chunks", "Outro"))
    assert catalog_text(v) == "Title. line one line two. Chapters: Intro; Chunks; Outro"
    q = concept_query(concept())
    assert q.startswith("Text chunking. splitting documents") and "Key terms: chunk size, overlap" in q
