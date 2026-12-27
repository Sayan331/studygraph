"""
core_planner.py - plans one subject from a blank form, to make a subject core (scripts/subject_core.py).

Why this file exists:
- A core must not carry anything of a particular learner. So the planner is given the subject's name and nothing else: no background, no target
  role, no saved profile, no roadmap, and no web search results.
- The planning itself is the same code a learner's roadmap uses; only what goes in and where the answer goes differ.

It asks the model, so it spends the owner's own key. Finished steps of the new planner are handed to `save`, and a second run skips them.
"""
from collections.abc import Callable
from typing import Any

from app.agents import architect, area_planner, market_analyst, profiler
from app.ingestion.embedder import Embedder
from app.schemas.cores import CoreFile
from app.schemas.graph import MarketSnapshot
from app.schemas.profile import Intake, LearnerProfile


async def plan_subject(subject: str, *, planner: str, provider: str, api_key: str, embedder: Embedder, saved: dict[str, Any],
                       save: Callable[[dict[str, Any]], None], must_share: float) -> tuple[Any, list[str], dict[str, str], list[str]]:
    """Returns (concept graph, study order, {slug: priority}, the models that answered). `saved` is updated and handed to `save` after each step."""
    intake = Intake(topics=[subject])
    models: list[str] = list(saved.get("models", []))

    def keep(key: str, value: Any, *results) -> None:
        saved[key] = value
        models.extend(r.calls[-1].model for r in results if r.calls[-1].model not in models)
        saved["models"] = models
        save(saved)

    if "profile" not in saved:
        extra = {"planner": True} if planner == "new" else {}
        result = await profiler.build_profile(intake, {}, provider=provider, api_key=api_key, patience="background", **extra)
        keep("profile", result.value.model_dump(mode="json"), result)
    profile = LearnerProfile.model_validate(saved["profile"])
    if "market" not in saved:
        result = await market_analyst.analyse(subject, "", provider=provider, api_key=api_key, search=None, patience="background")
        keep("market", result.value.model_dump(mode="json"), result)
    market = MarketSnapshot.model_validate(saved["market"])

    if planner == "new":
        async def save_step(patch: dict[str, Any], _numbers: dict[str, int]) -> None:
            saved.setdefault("steps", {}).update(patch)
            save(saved)

        async def no_checkpoint(*_) -> None:
            return None

        plan = await area_planner.build_plan(intake, profile, market, provider=provider, api_key=api_key,
                                             saved=saved.get("steps", {}), save=save_step, embedder=embedder, checkpoint=no_checkpoint)
        models.extend(m for m in plan.record.get("models", {}).values() if m not in models)
        return plan.graph, plan.order, {slug: priority for slug, (priority, _) in plan.priorities.items()}, models

    result = await architect.build_graph(intake, profile, market, provider=provider, api_key=api_key)
    models.extend(c.model for c in result.calls if c.model not in models)
    graph = result.value
    order = architect.study_order(graph)
    # The old planner gives each topic a weight but no priority: the heaviest share is must-know.
    weight = {c.slug: c.market_weight for c in graph.concepts}
    heaviest = sorted(order, key=lambda slug: (-weight[slug], order.index(slug)))[:int(must_share * len(order))]
    return graph, order, {slug: "must" if slug in heaviest else "good" for slug in order}, models


def _topics(core: CoreFile) -> list[tuple[str, str]]:
    return [(c.id, f"{c.title}. {c.description}") for c in core.concepts]


async def topic_similarity(core: CoreFile, others: list[CoreFile], embedder: Embedder) -> dict[tuple[str, str, str], float]:
    """How alike each topic of `core` is to each topic of other subjects' cores, by meaning (the free local model): {(topic, their subject,
    their topic): 0-1}. Publishing refuses undecided pairs that are close."""
    theirs = [(other.subject, topic, text) for other in others for topic, text in _topics(other)]
    if not theirs:
        return {}
    mine = _topics(core)
    vectors = await embedder.embed([text for _, text in mine] + [text for _, _, text in theirs])
    return {(topic, subject, their): sum(a * b for a, b in zip(vectors[i], vectors[len(mine) + j]))
            for i, (topic, _) in enumerate(mine) for j, (subject, their, _) in enumerate(theirs)}


async def alike_within(core: CoreFile, embedder: Embedder, at: float) -> list[tuple[float, str, str]]:
    """Pairs of the core's OWN topics that look like one lesson, closest first. A list for a person to read, not a refusal."""
    topics = _topics(core)
    vectors = await embedder.embed([text for _, text in topics])
    pairs = [(sum(a * b for a, b in zip(vectors[i], vectors[j])), topics[i][0], topics[j][0])
             for i in range(len(topics)) for j in range(i + 1, len(topics))]
    return sorted((p for p in pairs if p[0] >= at), reverse=True)
