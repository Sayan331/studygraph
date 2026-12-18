"""
architect.py - the curriculum architect agent ("the interviewer").

Why this file exists:
- Turns topic + learner profile + market snapshot into a ConceptGraph: modules, concepts with
  interview questions, and typed edges. Everything later attaches to this graph.
- Strong tier with medium thinking, plus a long timeout: the output is large (up to ~45 concepts)
  and quality matters most here. Falls back to the cheap model if the strong one is overloaded.
- After the schema checks pass, code checks the prerequisites for cycles (toposort). If there is
  one, the model gets ONE chance to fix it, told exactly which loop it made.
- study_order() gives the learning order: prerequisites always first; among concepts that are
  ready, earlier module first, then foundation before core before advanced, then higher market
  weight first. (Module position was added after: without it the order jumped
  between modules.)
"""
import json

from app.algorithms.toposort import CycleError, topological_order
from app.llm.gateway import Thinking, Tier
from app.llm.prompts import load_prompt
from app.llm.structured import StructuredResult, generate_structured
from app.schemas.graph import ConceptGraph, MarketSnapshot
from app.schemas.profile import Intake, LearnerProfile

LEVEL_RANK = {"foundation": 0, "core": 1, "advanced": 2}


def prerequisite_pairs(graph: ConceptGraph) -> list[tuple[str, str]]:
    return [(e.source, e.target) for e in graph.edges if e.kind == "prerequisite"]


def study_order(graph: ConceptGraph) -> list[str]:
    """Concept slugs in learning order. Raises CycleError if prerequisites loop."""
    module_position = {m.slug: i for i, m in enumerate(graph.modules)}
    rank = {
        c.slug: (module_position[c.module], LEVEL_RANK[c.level], -c.market_weight)
        for c in graph.concepts
    }
    return topological_order(
        [c.slug for c in graph.concepts], prerequisite_pairs(graph), priority=lambda slug: rank[slug]
    )


def _context(intake: Intake, profile: LearnerProfile, market: MarketSnapshot) -> str:
    return (
        f"<topics>{json.dumps(intake.topics, ensure_ascii=False)}</topics>\n"
        f"<goal>{intake.goal}; target role: {intake.target_role or 'not specified'}</goal>\n"
        f"<profile>\n{profile.model_dump_json(indent=2)}\n</profile>\n"
        f"<market>\n{market.model_dump_json(indent=2)}\n</market>"
    )


async def build_graph(
    intake: Intake,
    profile: LearnerProfile,
    market: MarketSnapshot,
    *,
    provider: str,
    api_key: str,
    tier: Tier = "strong",
    model_override: str | None = None,
    thinking: Thinking | None = "medium",
) -> StructuredResult[ConceptGraph]:
    """Build and validate the concept graph, including one repair round for cycles."""
    settings = {
        "provider": provider,
        "api_key": api_key,
        "system": load_prompt("architect"),
        "tier": tier,
        "model_override": model_override,
        "thinking": thinking,
        "max_tokens": 16000,      # a full graph is long
        "timeout": 300,           # big output on a busy free tier
        "fallback_to_cheap": True,
    }
    user = _context(intake, profile, market)
    result = await generate_structured(ConceptGraph, user=user, **settings)

    try:
        study_order(result.value)
        return result
    except CycleError as err:
        repair = (
            f"{user}\n\nYour previous draft had a prerequisite cycle: {' -> '.join(err.cycle)}.\n"
            f"<draft>\n{result.value.model_dump_json()}\n</draft>\n"
            "Return the full corrected graph. Remove or reverse the edge that is wrong so that "
            "no prerequisites form a loop."
        )
        fixed = await generate_structured(ConceptGraph, user=repair, **settings)
        study_order(fixed.value)  # still a cycle? CycleError goes up to the caller
        fixed.calls = result.calls + fixed.calls
        return fixed