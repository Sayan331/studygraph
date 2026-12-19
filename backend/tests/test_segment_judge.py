"""
test_segment_judge.py - the judge agent with a mocked LLM (no network).

Why: the model's answer is untrusted. Code must map verdicts to the right chunks, fill gaps, keep transcript text
out of summaries, and send the concept and chunks in tagged form.
"""
import asyncio
from types import SimpleNamespace

from app.agents import segment_judge as sj
from app.agents.segment_judge import JudgeChunk, concept_key, copies_transcript, judge_chunks, reconcile
from app.schemas.graph import Concept
from app.schemas.mapping import ChunkVerdict, VerdictBatch


def concept():
    return Concept(slug="rag.chunking", title="Text Chunking!", module="rag", level="core", description="Splitting documents.",
                   why_it_matters="x", relates_to_summary="y", key_terms=["chunk size", "overlap"], est_minutes=20)


CHUNKS = [JudgeChunk(11, 0, 70, "we split the documents into chunks of five hundred tokens with some overlap between them"),
          JudgeChunk(12, 60, 130, "now let us talk about something else entirely like deployment")]


def verdict(ref, coverage=2, summary="Explains splitting."):
    return ChunkVerdict(ref=ref, coverage=coverage, depth="working", clarity=2, summary=summary)


def test_concept_key_ignores_case_and_punctuation():
    assert concept_key(concept()) == "text chunking"


def test_copy_detection_flags_long_shared_runs_only():
    chunk = CHUNKS[0].text
    assert copies_transcript("it says we split the documents into chunks of five hundred tokens", chunk)
    assert not copies_transcript("Shows how splitting documents into pieces keeps context together.", chunk)
    assert not copies_transcript("short", chunk)


def test_reconcile_maps_refs_ignores_unknown_and_fills_missing_with_coverage_zero():
    out = reconcile(CHUNKS, VerdictBatch(verdicts=[verdict("c1", 3), verdict("c9", 3), verdict("C1", 1)]))
    assert out[11].coverage == 3                                      # the first verdict for c1 wins
    assert out[12].coverage == 0 and out[12].summary == ""            # the model skipped c2
    assert set(out) == {11, 12}


def test_reconcile_blanks_a_summary_that_copies_the_transcript():
    copied = "we split the documents into chunks of five hundred tokens with some overlap"
    out = reconcile(CHUNKS, VerdictBatch(verdicts=[verdict("c1", 3, copied)]))
    assert out[11].summary == "" and out[11].coverage == 3


def test_judge_makes_one_cheap_background_call_and_returns_model_name(monkeypatch):
    seen = {}

    async def fake_generate(schema, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(value=VerdictBatch(verdicts=[verdict("c1", 3), verdict("c2", 0, "")]), calls=[SimpleNamespace(model="gemini/flash-lite")])

    monkeypatch.setattr(sj, "generate_structured", fake_generate)
    verdicts, model = asyncio.run(judge_chunks(concept(), CHUNKS, provider="gemini", api_key="k"))
    assert (seen["tier"], seen["patience"]) == ("cheap", "background") and model == "gemini/flash-lite"
    assert "<concept>" in seen["user"] and "<c1>we split" in seen["user"] and "<c2>now let us" in seen["user"]
    assert "Key terms: chunk size, overlap" in seen["user"] and "segment judge" in seen["system"]
    assert verdicts[11].coverage == 3 and verdicts[12].coverage == 0


def test_no_chunks_means_no_llm_call(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("must not be called")
    monkeypatch.setattr(sj, "generate_structured", boom)
    assert asyncio.run(judge_chunks(concept(), [], provider="gemini", api_key="k")) == ({}, "")
