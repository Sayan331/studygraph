"""
market_analyst.py - the market analyst agent.

Why this file exists:
- For a domain and target role, lists the skills employers test most, each with a weight (0-1)
  and a trend. The architect uses the weights to decide where to go deeper.
- limitation: no web search yet (that arrives in), so the model uses its own knowledge.
  Code - not the model - sets verified=False and clears sources, so a saved snapshot can never
  claim to be live market data.
Cheap tier: this is recall and ranking, not deep reasoning. Snapshots get cached per domain later.
"""
from app.llm.prompts import load_prompt
from app.llm.structured import StructuredResult, generate_structured
from app.schemas.graph import MarketSnapshot


async def analyse(
    domain: str, target_role: str, *, provider: str, api_key: str
) -> StructuredResult[MarketSnapshot]:
    """Skill-demand snapshot for one domain, from the model's own knowledge (unverified)."""
    result = await generate_structured(
        MarketSnapshot,
        provider=provider,
        api_key=api_key,
        system=load_prompt("market_analyst"),
        user=f"<domain>{domain}</domain>\n<role>{target_role or 'not specified'}</role>",
        tier="cheap",
        max_tokens=3072,
    )

    # Code owns these fields: the model must not decide what counts as verified.
    snapshot = result.value
    snapshot.domain = domain
    snapshot.verified = False
    snapshot.sources = []
    return result