"""
test_market_analyst_search.py - the market analyst can use web search: sources are real URLs chosen by code, `verified` is set by code.
"""
import asyncio
from types import SimpleNamespace

import pytest

from app.agents import market_analyst
from app.ingestion.ledger import BudgetExceeded
from app.ingestion.transcripts import ProviderFailed
from app.ingestion.websearch import SearchResult
from app.schemas.graph import MarketSnapshot, SkillWeight


def snapshot(sources=()):
    return MarketSnapshot(domain="model said", skills=[SkillWeight(skill="RAG", category="fundamental", weight=0.9, trend="rising", note="n")],
                          verified=True, sources=list(sources))


class Search:
    def __init__(self, results=None, error=None):
        self.results, self.error, self.queries = results or [], error, []

    async def search(self, query, max_results):
        self.queries.append(query)
        if self.error:
            raise self.error
        return self.results


RESULTS = [SearchResult(title="Top AI interview topics", url="https://jobs.example/ai", snippet="RAG and evals are asked often"),
           SearchResult(title="Hiring report", url="https://report.example/2026", snippet="LLM engineers in demand")]


@pytest.fixture
def llm(monkeypatch):
    seen = {}

    async def fake(schema, **kw):
        seen.update(kw)
        return SimpleNamespace(value=seen.get("answer") or snapshot(["s1", "s2", "s9", "https://made-up.example"]), calls=[SimpleNamespace(model="m")])

    monkeypatch.setattr(market_analyst, "generate_structured", fake)
    return seen


def run(**kw):
    return asyncio.run(market_analyst.analyse("RAG", "ML engineer", provider="gemini", api_key="k", **kw))


def test_without_search_nothing_changes_and_the_snapshot_is_unverified(llm):
    out = run()
    assert out.value.verified is False and out.value.sources == [] and out.value.domain == "RAG" and "<sources>" not in llm["user"]


def test_with_search_the_model_sees_numbered_sources_and_only_real_refs_become_urls(llm):
    search = Search(RESULTS)
    out = run(search=search)
    assert "ref=\"s1\"" in llm["user"] and "RAG and evals are asked often" in llm["user"] and len(search.queries) == 2
    assert out.value.verified is True and out.value.sources == ["https://jobs.example/ai", "https://report.example/2026"]
    assert out.value.domain == "RAG"


def test_a_snapshot_that_cites_no_real_source_stays_unverified(llm):
    llm["answer"] = snapshot(["s9", "https://made-up.example"])
    out = run(search=Search(RESULTS))
    assert out.value.verified is False and out.value.sources == []


@pytest.mark.parametrize("error", [ProviderFailed("down"), BudgetExceeded("web_searches", 800, 1, 800)])
def test_a_failed_or_refused_search_falls_back_to_the_unverified_snapshot(llm, error):
    out = run(search=Search(error=error))
    assert out.value.verified is False and out.value.sources == [] and "<sources>" not in llm["user"]


def test_no_results_means_no_sources_block_and_unverified(llm):
    out = run(search=Search([]))
    assert out.value.verified is False and "<sources>" not in llm["user"]
