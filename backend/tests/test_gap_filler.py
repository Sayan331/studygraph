"""
test_gap_filler.py - the gap filler agent: article picks and the labelled note are validated by code (no network, LLM mocked).

Why: a fallback must never invent a link, never store a site's text, and never pose as a video or as someone else's writing.
"""
import asyncio
from types import SimpleNamespace

import pytest

from app.agents import gap_filler
from app.agents.gap_filler import NOTE_LABEL, build_article_message, reconcile_articles, run_article_picker, run_note_writer
from app.ingestion.websearch import SearchResult
from app.schemas.fallback import ArticlePick, ArticlePicks, NoteDraft
from app.schemas.graph import Concept

RESULTS = [
    SearchResult(title="HNSW explained", url="https://blog.example/hnsw", snippet="Hierarchical navigable small world graphs..."),
    SearchResult(title="HNSW video", url="https://www.youtube.com/watch?v=abc", snippet="video"),
    SearchResult(title="Pinecone guide", url="https://docs.example/hnsw", snippet="A guide to indexes"),
    SearchResult(title="Other", url="https://other.example/x", snippet="unrelated"),
]


def concept():
    return Concept(slug="hnsw", title="HNSW Graph Indexing", module="indexing", level="core", description="graph-based ANN index",
                   why_it_matters="fast vector search", relates_to_summary="builds on ANN", key_terms=["ef_search", "layers"], est_minutes=40)


def pick(ref, relevance=3, summary="Explains layers and greedy search. Good for interviews.", section="How HNSW search works"):
    return ArticlePick(ref=ref, relevance=relevance, summary=summary, section=section)


def run(coro):
    return asyncio.run(coro)


def test_the_prompt_lists_numbered_results_with_snippets_and_no_youtube_links():
    msg = build_article_message(concept(), RESULTS)
    assert 'ref="r1"' in msg and "HNSW explained" in msg and "Hierarchical navigable" in msg
    assert "youtube.com" not in msg and "HNSW Graph Indexing" in msg


def test_only_real_refs_with_enough_relevance_are_kept_best_first_at_most_two():
    shown = [r for r in RESULTS if "youtube" not in r.url]
    out = reconcile_articles(shown, ArticlePicks(picks=[pick("r2", 2), pick("r9", 3), pick("r1", 3), pick("r3", 1)]), max_items=2)
    assert [(i.url, i.title) for i in out] == [("https://blog.example/hnsw", "HNSW explained"), ("https://docs.example/hnsw", "Pinecone guide")]
    assert all(i.kind == "article" and i.source == "web_search" for i in out)


def test_duplicates_and_empty_summaries_are_dropped_and_long_text_is_cut():
    shown = [r for r in RESULTS if "youtube" not in r.url]
    out = reconcile_articles(shown, ArticlePicks(picks=[pick("r1", 3, "x" * 500, "s" * 300), pick("r1"), pick("r2", 3, "   ")]), max_items=3)
    assert len(out) == 1 and len(out[0].summary) <= 303 and len(out[0].section) <= 103


def test_article_text_is_never_part_of_the_item():
    out = reconcile_articles(RESULTS[:1], ArticlePicks(picks=[pick("r1")]), max_items=1)
    assert "Hierarchical navigable" not in out[0].model_dump_json()               # the provider snippet is read, never stored


def test_the_picker_makes_one_cheap_call_and_skips_youtube_results(monkeypatch):
    seen = {}

    async def fake(model, **kw):
        seen.update(kw)
        return SimpleNamespace(value=ArticlePicks(picks=[pick("r1")]), calls=[SimpleNamespace(model="m")])

    monkeypatch.setattr(gap_filler, "generate_structured", fake)
    out = run(run_article_picker(concept(), RESULTS, provider="gemini", api_key="k", max_items=2))
    assert seen["tier"] == "cheap" and seen["patience"] == "background" and "youtube.com" not in seen["user"]
    assert [i.url for i in out] == ["https://blog.example/hnsw"]


def test_no_usable_results_means_no_llm_call(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("must not be called")

    monkeypatch.setattr(gap_filler, "generate_structured", boom)
    assert run(run_article_picker(concept(), RESULTS[1:2], provider="gemini", api_key="k", max_items=2)) == []


def test_the_note_is_labelled_cut_and_marked_as_ours(monkeypatch):
    async def fake(model, **kw):
        return SimpleNamespace(value=NoteDraft(text="HNSW builds layered graphs. " * 60), calls=[SimpleNamespace(model="m")])

    monkeypatch.setattr(gap_filler, "generate_structured", fake)
    item = run(run_note_writer(concept(), provider="gemini", api_key="k"))
    assert item.kind == "note" and item.source == "studygraph" and item.title == NOTE_LABEL and item.url == ""
    assert 0 < len(item.summary) <= 703
