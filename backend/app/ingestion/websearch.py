"""
websearch.py - web search behind one small interface: Tavily (default) or Serper.

Why this file exists:
- The gap filler (articles) and the market analyst (real sources) need web search. Free plans change often, so the rest of the app only
  knows `WebSearchProvider.search(query, max_results)`; switching provider is one line in config/limits.yaml (`web_search.provider`).
- A search spends a limited shared quota, so exactly like Supadata: the ledger reserves 1 search BEFORE the request (`web_searches`,
  monthly cap, in credits), a 5xx / 429 / network failure refunds it, and there are NO retry loops. `LimitedSearch` adds a per-roadmap cap.
- The API key comes from backend/.env (TAVILY_API_KEY / SERPER_API_KEY), is sent only in a header, and never appears in an error message.
- Only a short snippet comes back with each result. It is used in memory to write OUR OWN summary and is never stored or returned
  (articles are link + section + our summary, never their text).

Things a beginner may find surprising:
- A rejected key (401/403) is not refunded: the provider said no, so no search happened, but we also tell the maintainer loudly instead of
  retrying. A 5xx is refunded because the provider says it did not charge.
"""
import logging
from typing import Protocol

import httpx
from pydantic import BaseModel

from app.ingestion.ledger import BudgetExceeded, Ledger
from app.ingestion.transcripts import ProviderFailed
from app.limits import WebSearchLimits, get_limits

log = logging.getLogger("studygraph.websearch")


class SearchNotConfigured(Exception):
    """The chosen provider has no API key in .env."""


class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str = ""


class WebSearchProvider(Protocol):
    async def search(self, query: str, max_results: int) -> list[SearchResult]: ...


def _clean(rows: list[dict], url_key: str, text_key: str, max_results: int) -> list[SearchResult]:
    out: list[SearchResult] = []
    for row in rows:
        url = str(row.get(url_key) or "")
        if not url.startswith(("http://", "https://")):
            continue
        out.append(SearchResult(title=str(row.get("title") or url)[:300], url=url, snippet=str(row.get(text_key) or "")[:600]))
        if len(out) == max_results:
            break
    return out


class _HttpSearch:
    name = ""

    def __init__(self, api_key: str, ledger: Ledger, http: httpx.AsyncClient | None = None, limits: WebSearchLimits | None = None) -> None:
        self._key = api_key
        self._ledger = ledger
        self._limits = limits or get_limits().web_search
        self._http = http or httpx.AsyncClient(timeout=self._limits.timeout_seconds)

    @property
    def credits(self) -> int:
        """What one search costs in provider credits (the ledger counts credits, not searches)."""
        return 1

    def _request(self, query: str, max_results: int) -> tuple[str, dict, dict]:
        raise NotImplementedError

    def _parse(self, data: dict, max_results: int) -> list[SearchResult]:
        raise NotImplementedError

    async def search(self, query: str, max_results: int) -> list[SearchResult]:
        query = query.strip()
        if not query:
            raise ValueError("empty search query")
        max_results = max(1, min(max_results, self._limits.results_per_search))
        await self._ledger.spend("web_searches", self.credits)                  # reserve first; BudgetExceeded means nothing is sent
        url, headers, body = self._request(query, max_results)
        try:
            response = await self._http.post(url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            await self._ledger.refund("web_searches", self.credits)
            raise ProviderFailed(f"{self.name} request failed: {type(exc).__name__}") from None
        if response.status_code in (401, 403):
            raise ProviderFailed(f"{self.name} rejected the API key (HTTP {response.status_code}); check the key in backend/.env")
        if response.status_code == 429 or response.status_code >= 500:
            await self._ledger.refund("web_searches", self.credits)
            raise ProviderFailed(f"{self.name} is busy or down (HTTP {response.status_code})")
        if response.status_code != 200:
            raise ProviderFailed(f"{self.name} answered HTTP {response.status_code}")
        try:
            data = response.json()
            results = self._parse(data, max_results)
        except (ValueError, TypeError, AttributeError):
            raise ProviderFailed(f"{self.name} sent an answer we could not read") from None
        log.info("%s search: %d results", self.name, len(results))      # never the key; the query stays out of the log too
        return results


class TavilySearch(_HttpSearch):
    name = "Tavily"

    @property
    def credits(self) -> int:
        return 2 if self._limits.search_depth == "advanced" else 1

    def _request(self, query: str, max_results: int) -> tuple[str, dict, dict]:
        return ("https://api.tavily.com/search", {"Authorization": f"Bearer {self._key}"},
                {"query": query, "max_results": max_results, "search_depth": self._limits.search_depth,
                 "include_answer": False, "include_raw_content": False})

    def _parse(self, data: dict, max_results: int) -> list[SearchResult]:
        return _clean(data["results"], "url", "content", max_results)


class SerperSearch(_HttpSearch):
    name = "Serper"

    def _request(self, query: str, max_results: int) -> tuple[str, dict, dict]:
        return "https://google.serper.dev/search", {"X-API-KEY": self._key}, {"q": query, "num": max_results}

    def _parse(self, data: dict, max_results: int) -> list[SearchResult]:
        return _clean(data["organic"], "link", "snippet", max_results)


class LimitedSearch:
    """At most `max_searches` real searches per roadmap run, whatever the agents ask for."""

    def __init__(self, inner: WebSearchProvider, max_searches: int) -> None:
        self._inner, self._max, self.used = inner, max_searches, 0

    async def search(self, query: str, max_results: int) -> list[SearchResult]:
        if self.used >= self._max:
            raise BudgetExceeded("web_searches_per_roadmap", self.used, 1, self._max)
        self.used += 1
        return await self._inner.search(query, max_results)


def make_web_search(ledger: Ledger, tavily_key: str, serper_key: str, limits: WebSearchLimits | None = None) -> WebSearchProvider:
    limits = limits or get_limits().web_search
    if limits.provider == "tavily":
        if not tavily_key:
            raise SearchNotConfigured("Web search is set to Tavily but TAVILY_API_KEY is missing in backend/.env.")
        return TavilySearch(tavily_key, ledger, limits=limits)
    if not serper_key:
        raise SearchNotConfigured("Web search is set to Serper but SERPER_API_KEY is missing in backend/.env.")
    return SerperSearch(serper_key, ledger, limits=limits)
