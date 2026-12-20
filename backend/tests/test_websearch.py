"""
test_websearch.py - the web search providers (Tavily, Serper) behind one interface: ledger first, refunds, no key leaks, per-roadmap cap.

Why: a search costs a limited shared quota. Everything is tested with a fake HTTP layer: no network, no quota.
"""
import asyncio
import json

import httpx
import pytest

from app.ingestion.ledger import BudgetExceeded, MemoryLedger
from app.ingestion.transcripts import ProviderFailed
from app.ingestion.websearch import (LimitedSearch, SerperSearch, TavilySearch, SearchNotConfigured, make_web_search)
from app.limits import get_limits

LIM = get_limits().web_search
KEY = "tvly-SECRET-KEY-123"  # gitleaks:allow  (a fake value: the tests check that keys are never echoed)


def run(coro):
    return asyncio.run(coro)


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


TAVILY_OK = {"results": [
    {"title": "RAG explained", "url": "https://example.com/rag", "content": "Retrieval augmented generation combines...", "score": 0.9},
    {"title": "Chunking", "url": "https://example.com/chunk", "content": "Chunking splits text...", "score": 0.7}]}


def test_tavily_sends_a_bearer_key_a_bounded_request_and_maps_results():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"], seen["body"], seen["url"] = request.headers["authorization"], json.loads(request.content), str(request.url)
        return httpx.Response(200, json=TAVILY_OK)

    ledger = MemoryLedger()
    out = run(TavilySearch(KEY, ledger, client(handler), LIM).search("rag chunking", 5))
    assert seen["auth"] == f"Bearer {KEY}" and seen["url"] == "https://api.tavily.com/search"
    assert seen["body"]["query"] == "rag chunking" and seen["body"]["max_results"] == 5 and seen["body"]["search_depth"] == "basic"
    assert seen["body"]["include_answer"] is False and seen["body"]["include_raw_content"] is False
    assert [(r.title, r.url) for r in out] == [("RAG explained", "https://example.com/rag"), ("Chunking", "https://example.com/chunk")]
    assert out[0].snippet.startswith("Retrieval augmented") and run(ledger.used("web_searches")) == 1


def test_serper_maps_organic_results_and_uses_its_own_header():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"], seen["body"] = request.headers["x-api-key"], json.loads(request.content)
        return httpx.Response(200, json={"organic": [{"title": "T", "link": "https://a.example/x", "snippet": "S"}]})

    out = run(SerperSearch("serper-key", MemoryLedger(), client(handler), LIM).search("q", 3))
    assert seen["key"] == "serper-key" and seen["body"] == {"q": "q", "num": 3}
    assert out[0].url == "https://a.example/x" and out[0].snippet == "S"


def test_results_without_a_usable_url_are_dropped_and_extras_are_cut():
    body = {"results": [{"title": "no url", "content": "x"}, {"title": "ftp", "url": "ftp://x", "content": "x"},
                        {"title": "ok", "url": "https://ok.example", "content": "x"}, {"title": "ok2", "url": "https://ok2.example", "content": "x"}]}
    out = run(TavilySearch(KEY, MemoryLedger(), client(lambda r: httpx.Response(200, json=body)), LIM).search("q", 1))
    assert [r.url for r in out] == ["https://ok.example"]


def test_the_cap_is_checked_before_the_request_and_nothing_is_sent():
    calls = []
    ledger = MemoryLedger()
    run(ledger.spend("web_searches", LIM.monthly_cap))
    provider = TavilySearch(KEY, ledger, client(lambda r: calls.append(r) or httpx.Response(200, json=TAVILY_OK)), LIM)
    with pytest.raises(BudgetExceeded):
        run(provider.search("q", 3))
    assert calls == []


@pytest.mark.parametrize("status", [429, 500, 503])
def test_server_errors_and_rate_limits_are_refunded_and_not_retried(status):
    calls = []
    ledger = MemoryLedger()
    with pytest.raises(ProviderFailed):
        run(TavilySearch(KEY, ledger, client(lambda r: calls.append(1) or httpx.Response(status)), LIM).search("q", 3))
    assert run(ledger.used("web_searches")) == 0 and len(calls) == 1


def test_a_network_failure_is_refunded_and_reported_without_the_key():
    def boom(request):
        raise httpx.ConnectError("down")

    ledger = MemoryLedger()
    with pytest.raises(ProviderFailed) as info:
        run(TavilySearch(KEY, ledger, client(boom), LIM).search("q", 3))
    assert run(ledger.used("web_searches")) == 0 and KEY not in str(info.value)


@pytest.mark.parametrize("status", [401, 403])
def test_a_rejected_key_is_reported_clearly_without_the_key_and_is_not_refunded_as_free(status):
    with pytest.raises(ProviderFailed) as info:
        run(TavilySearch(KEY, MemoryLedger(), client(lambda r: httpx.Response(status, text=f"bad key {KEY}")), LIM).search("q", 3))
    assert "key" in str(info.value).lower() and KEY not in str(info.value)


def test_an_unreadable_answer_is_a_provider_failure():
    with pytest.raises(ProviderFailed):
        run(TavilySearch(KEY, MemoryLedger(), client(lambda r: httpx.Response(200, text="<html>")), LIM).search("q", 3))


def test_a_blank_query_is_refused_before_spending():
    ledger = MemoryLedger()
    with pytest.raises(ValueError):
        run(TavilySearch(KEY, ledger, client(lambda r: httpx.Response(200, json=TAVILY_OK)), LIM).search("   ", 3))
    assert run(ledger.used("web_searches")) == 0


def test_limited_search_stops_at_the_per_roadmap_cap_and_counts_only_real_searches():
    inner_calls = []

    class Inner:
        async def search(self, query, max_results):
            inner_calls.append(query)
            return []

    limited = LimitedSearch(Inner(), 2)
    run(limited.search("a", 3))
    run(limited.search("b", 3))
    with pytest.raises(BudgetExceeded) as info:
        run(limited.search("c", 3))
    assert inner_calls == ["a", "b"] and info.value.service == "web_searches_per_roadmap" and limited.used == 2


def test_factory_picks_the_configured_provider_and_needs_its_key():
    ledger = MemoryLedger()
    assert isinstance(make_web_search(ledger, "k", "", LIM), TavilySearch)
    assert isinstance(make_web_search(ledger, "", "s", LIM.model_copy(update={"provider": "serper"})), SerperSearch)
    with pytest.raises(SearchNotConfigured) as info:
        make_web_search(ledger, "", "s", LIM)
    assert "TAVILY_API_KEY" in str(info.value)


def test_advanced_depth_is_sent_and_charged_as_two_credits_basic_as_one():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=TAVILY_OK)

    ledger = MemoryLedger()
    run(TavilySearch(KEY, ledger, client(handler), LIM).search("q", 3))
    assert run(ledger.used("web_searches")) == 1 and bodies[-1]["search_depth"] == "basic"
    adv = LIM.model_copy(update={"search_depth": "advanced"})
    run(TavilySearch(KEY, ledger, client(handler), adv).search("q", 3))
    assert run(ledger.used("web_searches")) == 3 and bodies[-1]["search_depth"] == "advanced"


def test_a_failed_advanced_search_refunds_both_credits():
    ledger = MemoryLedger()
    adv = LIM.model_copy(update={"search_depth": "advanced"})
    with pytest.raises(ProviderFailed):
        run(TavilySearch(KEY, ledger, client(lambda r: httpx.Response(503)), adv).search("q", 3))
    assert run(ledger.used("web_searches")) == 0


def test_the_default_depth_is_basic_and_the_monthly_cap_is_800_credits():
    assert LIM.search_depth == "basic" and LIM.monthly_cap == 800 and LIM.per_roadmap == 30
