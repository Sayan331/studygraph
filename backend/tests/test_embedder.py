"""
test_embedder.py - the embedder interface, the fake used by every other test, and (opt-in) the real model.

The default `pytest` run needs no network and no model download. The real-model test runs only with
RUN_SLOW=1 (it downloads ~130 MB the first time) and checks what we actually rely on: 384 dimensions, unit
length, and that related texts are closer than unrelated ones.
"""
import asyncio
import math
import os

import pytest

from app.ingestion.embedder import FakeEmbedder, FastEmbedder, to_pgvector


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def test_fake_vectors_are_deterministic_unit_length_and_right_size():
    fake = FakeEmbedder()
    a, a2 = asyncio.run(fake.embed(["Chunking in RAG"])), asyncio.run(FakeEmbedder().embed(["chunking in rag!"]))
    assert len(a[0]) == 384 and a == a2                      # case and punctuation do not matter
    assert math.isclose(dot(a[0], a[0]), 1.0, rel_tol=1e-9)
    assert asyncio.run(fake.embed([])) == []


def test_fake_vectors_put_shared_words_closer():
    fake = FakeEmbedder()
    q, near, far = asyncio.run(fake.embed(["vector database indexing", "indexing a vector database with HNSW", "baking sourdough bread"]))
    assert dot(q, near) > dot(q, far) + 0.2


def test_to_pgvector_text_form():
    assert to_pgvector([0.5, -1.0, 0.25]) == "[0.5,-1,0.25]"


def test_fast_embedder_reads_its_settings_from_limits_without_loading_the_model():
    e = FastEmbedder()
    assert (e.model_name, e.dimensions, e._model) == ("BAAI/bge-small-en-v1.5", 384, None)


@pytest.mark.slow
@pytest.mark.skipif(os.environ.get("RUN_SLOW") != "1", reason="loads the real model; set RUN_SLOW=1")
def test_real_model_gives_384_unit_vectors_and_sensible_similarity():
    real = FastEmbedder()
    # Measured 19 Dec: a bare acronym ("RAG") is ambiguous for this model (0.474 to the RAG sentence vs 0.481 to a
    # cookie recipe: no signal). Concept queries must carry words, so the mapper always embeds
    # title + description + key terms, never a bare name (see plan, retrieval step).
    q, rel, unrel = asyncio.run(real.embed([
        "Retrieval-augmented generation (RAG). Combines a retriever with a generator so answers cite sources. Key terms: retriever, context, grounding",
        "Retrieval-augmented generation grounds a language model's answer in retrieved documents",
        "A recipe for chocolate chip cookies with brown butter"]))
    assert len(q) == 384 and math.isclose(dot(q, q), 1.0, abs_tol=1e-3)
    assert dot(q, rel) > dot(q, unrel) + 0.2
