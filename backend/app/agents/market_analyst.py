"""Summarize market demand for one learning domain."""
import logging
from urllib.parse import urlparse

from app.ingestion.ledger import BudgetExceeded
from app.ingestion.transcripts import ProviderFailed
from app.ingestion.websearch import SearchResult, WebSearchProvider
from app.llm.gateway import Patience
from app.llm.prompts import load_prompt
from app.llm.structured import StructuredResult, generate_structured
from app.schemas.graph import MarketSnapshot


log = logging.getLogger("studygraph.market")
QUERIES = 2


async def _find_sources(domain: str, target_role: str, search: WebSearchProvider) -> list[SearchResult]:
    role = target_role or "entry level"
    found: list[SearchResult] = []
    for query in (f"{domain} interview questions skills asked {role} 2026", f"{domain} {role} job requirements skills in demand"):
        try:
            found += await search.search(query, 5)
        except (ProviderFailed, BudgetExceeded) as err:
            log.warning("market analyst search skipped: %s", err)
            break
    seen: set[str] = set()
    return [r for r in found if not (r.url in seen or seen.add(r.url))]


def sources_block(results: list[SearchResult]) -> str:
    rows = "\n".join(f'<source ref="s{n}"><title>{r.title}</title><site>{(urlparse(r.url).hostname or "").removeprefix("www.")}</site>'
                     f"<snippet>{r.snippet}</snippet></source>" for n, r in enumerate(results, start=1))
    return f"\n<sources>\n{rows}\n</sources>"


def cited_urls(cited: list[str], results: list[SearchResult]) -> list[str]:
    urls: list[str] = []
    for ref in cited:
        ref = ref.strip().lower()
        if ref.startswith("s") and ref[1:].isdigit() and 1 <= int(ref[1:]) <= len(results) and results[int(ref[1:]) - 1].url not in urls:
            urls.append(results[int(ref[1:]) - 1].url)
    return urls


async def analyse(
    domain: str, target_role: str, *, provider: str, api_key: str, search: WebSearchProvider | None = None,
    patience: Patience = "interactive", attempts: int = 1,
) -> StructuredResult[MarketSnapshot]:
    """Summarize skill demand using web sources or model knowledge."""
    results = await _find_sources(domain, target_role, search) if search is not None else []
    user = f"<domain>{domain}</domain>\n<role>{target_role or 'not specified'}</role>" + (sources_block(results) if results else "")
    result = await generate_structured(
        MarketSnapshot,
        provider=provider,
        api_key=api_key,
        system=load_prompt("market_analyst_web" if results else "market_analyst"),
        user=user,
        tier="cheap",
        max_tokens=3072,
        patience=patience,
        attempts=attempts,          # Retry the model call without repeating web searches.
    )

    # Code determines which fields count as verified.
    snapshot = result.value
    snapshot.domain = domain
    snapshot.sources = cited_urls(snapshot.sources, results)
    snapshot.verified = bool(snapshot.sources)
    return result