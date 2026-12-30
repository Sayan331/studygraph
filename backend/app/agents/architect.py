"""Build a validated roadmap outline and concept graph."""
import asyncio
import json
from collections.abc import Awaitable, Callable

from pydantic import BaseModel

from app import testing_hooks
from app.algorithms.toposort import CycleError, topological_order
from app.llm.gateway import LLMError, LLMResult, RetrySlot, Thinking, Tier, details_tier_for
from app.llm.prompts import load_prompt, render
from app.llm.structured import StructuredResult, generate_structured
from app.schemas.graph import (
    Concept, ConceptDetail, ConceptGraph, ConceptOutline, MarketSnapshot, Module, ModuleDetails,
)
from app.schemas.profile import Intake, LearnerProfile

LEVEL_RANK = {"foundation": 0, "core": 1, "advanced": 2}
DEPTH_RANGES = {"foundation": (15, 30), "core": (25, 40), "advanced": (30, 45)}
MINUTES_PER_CONCEPT = 35
DETAIL_CONCURRENCY = 2

Progress = Callable[[str], None]
Checkpoint = Callable[["ArchitectProgress"], Awaitable[None]]


class ArchitectProgress(BaseModel):
    """Work already done: the validated outline and the details of every finished module."""

    outline: ConceptOutline
    details: dict[str, ConceptDetail] = {}


class PartialGraphError(LLMError):
    """Raised when a complete graph cannot be built."""

    def __init__(self, message: str, kind: str, progress: ArchitectProgress, missing_modules: list[str]) -> None:
        super().__init__(message, kind)
        self.progress = progress
        self.missing_modules = missing_modules


def concept_range(profile: LearnerProfile) -> tuple[int, int]:
    """Choose how many concepts to request within the time budget."""
    low, high = DEPTH_RANGES[profile.target_depth]
    if profile.total_hours:
        high = max(8, min(high, profile.total_hours * 60 // MINUTES_PER_CONCEPT))
        low = min(low, high)
    return low, high


def prerequisite_pairs(graph: ConceptGraph | ConceptOutline) -> list[tuple[str, str]]:
    return [(e.source, e.target) for e in graph.edges if e.kind == "prerequisite"]


def study_order(graph: ConceptGraph | ConceptOutline) -> list[str]:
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


def _outline_problems(outline: ConceptOutline, low: int, high: int) -> list[str]:
    problems = []
    n = len(outline.concepts)
    if not low <= n <= high:
        problems.append(f"The outline has {n} concepts; it must have between {low} and {high}.")
    try:
        study_order(outline)
    except CycleError as err:
        problems.append(f"Prerequisite cycle: {' -> '.join(err.cycle)}. Remove or reverse the wrong edge.")
    return problems


# Include hidden reasoning tokens in the output budget.
OUTLINE_MAX_TOKENS = 14000
DETAILS_MAX_TOKENS = 12000  # Reserve output space for several concept details.
OUTLINE_TIMEOUT = 240  # Allow for provider queueing as well as generation time.


async def _outline(context: str, low: int, high: int, settings: dict) -> tuple[ConceptOutline, list[LLMResult]]:
    """Request and validate the concept outline."""
    settings = {**settings, "timeout": OUTLINE_TIMEOUT}
    system = render("architect_outline", min_concepts=str(low), max_concepts=str(high))
    result = await generate_structured(ConceptOutline, system=system, user=context, max_tokens=OUTLINE_MAX_TOKENS, **settings)
    calls = list(result.calls)

    problems = _outline_problems(result.value, low, high)
    if not problems:
        return result.value, calls

    repair = (
        f"{context}\n\nYour previous outline had these problems:\n"
        + "\n".join(f"- {p}" for p in problems)
        + f"\n<draft>\n{result.value.model_dump_json()}\n</draft>\nReturn the full corrected outline."
    )
    fixed = await generate_structured(ConceptOutline, system=system, user=repair, max_tokens=OUTLINE_MAX_TOKENS, **settings)
    calls += fixed.calls
    problems = _outline_problems(fixed.value, low, high)
    if problems:
        raise LLMError("The architect could not produce a valid outline: " + " ".join(problems), "bad_output")
    return fixed.value, calls


async def _module_details(
    module: Module, outline: ConceptOutline, context: str, settings: dict, only: list[str] | None = None
) -> tuple[dict[str, ConceptDetail], list[LLMResult]]:
    """Generate and validate the details for one module."""
    testing_hooks.maybe_fail_module(outline.modules.index(module) + 1)   # Test-only failure injection.
    wanted = only or [c.slug for c in outline.concepts if c.module == module.slug]
    # Match prompt order to the learner’s study order.
    titles = {c.slug: c.title for c in outline.concepts}
    ordered = "\n".join(f"{n}. {titles[slug]}" for n, slug in enumerate(study_order(outline), start=1))
    base = (
        f"{context}\n<outline>\n{outline.model_dump_json()}\n</outline>\n"
        f"<study_order>\n{ordered}\n</study_order>\n"
        f"<module>{module.slug}: {module.title}</module>\n"
        f"<module_concepts>{json.dumps(wanted)}</module_concepts>"
    )
    user, calls, missing = base, [], wanted
    for _ in (1, 2):
        result = await generate_structured(ModuleDetails, user=user, **settings)
        calls += result.calls
        got = {d.slug: d for d in result.value.concepts}
        missing = [s for s in wanted if s not in got]
        if not missing:
            return {s: got[s] for s in wanted}, calls
        user = f"{base}\n\nYour previous answer had no details for {missing}. Return details for exactly the listed concepts."
    raise LLMError(f"No details for {missing} in module '{module.slug}'.", "bad_output")


def _settings(
    provider: str, api_key: str, tier: Tier, model_override: str | None,
    thinking: Thinking | None, allow_fallback: bool,
) -> dict:
    return {
        "provider": provider,
        "api_key": api_key,
        "tier": tier,
        "model_override": model_override,
        "thinking": thinking,
        "timeout": 300,             # Large outputs use the longer patience setting.
        "fallback_to_cheap": allow_fallback,
        "patience": "background",
    }


async def write_module(
    module: Module, outline: ConceptOutline, slugs: list[str], intake: Intake, profile: LearnerProfile, market: MarketSnapshot, *,
    provider: str, api_key: str,
) -> dict[str, ConceptDetail]:
    settings = _settings(provider, api_key, details_tier_for(provider), None, "medium", True) | {
        "system": load_prompt("architect_details"), "max_tokens": DETAILS_MAX_TOKENS}
    found, _ = await _module_details(module, outline, _context(intake, profile, market), settings, only=slugs)
    return found


async def build_outline(
    intake: Intake,
    profile: LearnerProfile,
    market: MarketSnapshot,
    *,
    provider: str,
    api_key: str,
    tier: Tier = "strong",
    model_override: str | None = None,
    thinking: Thinking | None = "medium",
    allow_fallback: bool = True,
) -> tuple[ConceptOutline, list[LLMResult]]:
    """Build the outline without generating module details."""
    low, high = concept_range(profile)
    settings = _settings(provider, api_key, tier, model_override, thinking, allow_fallback)
    return await _outline(_context(intake, profile, market), low, high, settings)


async def build_graph(
    intake: Intake,
    profile: LearnerProfile,
    market: MarketSnapshot,
    *,
    provider: str,
    api_key: str,
    tier: Tier = "strong",
    details_tier: Tier | None = None,
    model_override: str | None = None,
    thinking: Thinking | None = "medium",
    on_progress: Progress | None = None,
    resume: ArchitectProgress | None = None,
    allow_fallback: bool = True,
    checkpoint: Checkpoint | None = None,
    free_slot_while_waiting: bool = False,
) -> StructuredResult[ConceptGraph]:
    """Build a graph from the outline and module details."""
    say = on_progress or (lambda _message: None)
    settings = _settings(provider, api_key, tier, model_override, thinking, allow_fallback)
    context = _context(intake, profile, market)
    calls: list[LLMResult] = []

    if resume:
        outline = resume.outline
        details = dict(resume.details)
        say(f"Resuming: outline kept, {len(details)} of {len(outline.concepts)} concepts already have details.")
    else:
        low, high = concept_range(profile)
        say(f"Outlining {low}-{high} concepts...")
        outline, calls = await _outline(context, low, high, settings)
        details: dict[str, ConceptDetail] = {}
        say(f"Outline: {len(outline.modules)} modules, {len(outline.concepts)} concepts. Writing details...")

    detail_settings = {
        **settings, "tier": details_tier or details_tier_for(provider),
        "system": load_prompt("architect_details"), "max_tokens": DETAILS_MAX_TOKENS,
    }
    gate = asyncio.Semaphore(DETAIL_CONCURRENCY)

    async def save_point() -> None:
        if checkpoint:
            await checkpoint(ArchitectProgress(outline=outline, details=dict(details)))

    await save_point()

    async def one_module(module: Module):
        async with RetrySlot(gate) if free_slot_while_waiting else gate:
            found = await _module_details(module, outline, context, detail_settings)
            details.update(found[0])
            say(f"  details done: {module.title}")
            await save_point()
            return found

    def finished(module: Module) -> bool:
        return all(c.slug in details for c in outline.concepts if c.module == module.slug)

    todo = [m for m in outline.modules if not finished(m)]

    # Let all modules finish before inspecting failures.
    outcomes = await asyncio.gather(*(one_module(m) for m in todo), return_exceptions=True)

    failed: list[Module] = []
    last_error: LLMError | None = None
    for module, outcome in zip(todo, outcomes):
        if isinstance(outcome, LLMError):
            failed.append(module)
            last_error = outcome
        elif isinstance(outcome, BaseException):
            raise outcome  # Propagate programming errors instead of treating them as provider failures.
        else:
            found, module_calls = outcome
            details.update(found)
            calls += module_calls

    # Retry failed modules individually after the parallel pass.
    # Do not retry quota exhaustion; keep completed modules.
    still_failed: list[Module] = []
    for i, module in enumerate(failed):
        if last_error is not None and last_error.kind == "quota_exhausted":
            still_failed += failed[i:]
            break
        say(f"  retrying alone: {module.title}")
        try:
            found, module_calls = await _module_details(module, outline, context, detail_settings)
        except LLMError as err:
            last_error = err
            still_failed.append(module)
            say(f"  still failing: {module.title} ({err.kind})")
            continue
        details.update(found)
        calls += module_calls
        say(f"  details done: {module.title}")
        await save_point()

    if still_failed:
        titles = [m.title for m in still_failed]
        raise PartialGraphError(
            f"Details are missing for {len(titles)} of {len(outline.modules)} modules "
            f"({', '.join(titles)}). Finished work was kept; run again to resume. Cause: {last_error}",
            last_error.kind if last_error else "other",
            ArchitectProgress(outline=outline, details=details),
            titles,
        )

    concepts = [
        Concept(
            slug=c.slug, title=c.title, module=c.module, level=c.level,
            est_minutes=c.est_minutes, market_weight=c.market_weight,
            **details[c.slug].model_dump(exclude={"slug"}),
        )
        for c in outline.concepts
    ]
    graph = ConceptGraph(modules=outline.modules, concepts=concepts, edges=outline.edges)
    return StructuredResult(value=graph, calls=calls)
