"""
market_analyst.py - the market analyst agent.

Why this file exists:
- For a domain and target role, lists the skills employers test most, each with a weight (0-1)
  and a trend. The architect uses the weights to decide where to go deeper.
- Without web search (no key, a refused or failed search, no results) the model uses its own knowledge and CODE sets
  verified=False and clears sources, so a saved snapshot can never claim to be live market data (an old rule, kept).
- With web search: code runs at most `QUERIES` searches, shows the model numbered sources (title, site and the
  provider's short snippet, never stored), and the model lists the refs it relied on. CODE maps those refs to the real URLs; unknown
  refs and anything that is not one of ours are dropped. `verified` is True only if at least one real source was cited. The snapshot is
  still the model's synthesis of snippets, so "verified" means "informed by these sources", not "every skill was checked".
Cheap tier: this is recall and ranking, not deep reasoning. Snapshots get cached per domain later.
"""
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
    """Map the model's refs (s1, s2, ...) to our real URLs. Anything that is not one of our refs is dropped."""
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
    """Skill-demand snapshot for one domain: from web sources when `search` works, otherwise from the model's own knowledge (unverified)."""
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
        attempts=attempts,          # only the model is asked again: the web searches above are not repeated
    )

    # Code owns these fields: the model must not decide what counts as verified.
    snapshot = result.value
    snapshot.domain = domain
    snapshot.sources = cited_urls(snapshot.sources, results)
    snapshot.verified = bool(snapshot.sources)
    return result