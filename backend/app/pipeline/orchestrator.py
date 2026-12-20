"""
orchestrator.py - one run for a whole roadmap: for each module resolve -> fill gaps -> build path, then the review loop.

Why this file exists:
- Before this graph, every stage was started by hand (three kinds of job per module). This is the single graph that does it all, as a LangGraph
  `StateGraph`: typed state, a conditional loop over the modules, and a final review node.
- The checkpoint is OUR OWN saved state, not a checkpointer library: every node first asks the database what is
  already done (`module_progress`: steps resolved, steps built; `is_reviewed`) and skips it. So after a crash or a restart, running the same
  request again repeats nothing that finished and loses nothing; transcripts, judgements and segments are cached by the stages themselves.
- Each node is a thin call into the existing stage functions (injected as callables, so this file is tested with fakes). A quota or LLM error
  in a stage stops the run and propagates to the job row; the fill and review stages record their own soft failures instead.
- Counts are summed in code; the job row stage reads like "module 2/7: resolving".
"""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph

from app.limits import get_limits

from app.schemas.review import ReviewRecord

log = logging.getLogger("studygraph.run")

SUMMED = ("credits_used", "units_used", "web_credits_used", "transcripts_fetched", "youtube_searches", "educator_vetoes", "educator_segments_reviewed")


@dataclass
class ModuleProgress:
    total: int          # steps in the module
    resolved: int       # steps the resolver has run for (they have segments or are flagged a gap)
    built: int          # steps the path builder has saved (`built_at`)

    @property
    def resolved_all(self) -> bool:
        return self.total > 0 and self.resolved >= self.total

    @property
    def built_all(self) -> bool:
        return self.total > 0 and self.built >= self.total


class RunStore(Protocol):
    async def module_ids(self, roadmap_id: str, user_id: str) -> list[str]: ...
    async def module_progress(self, roadmap_id: str, module_id: str) -> ModuleProgress: ...
    async def is_reviewed(self, roadmap_id: str) -> bool: ...


Stage = Callable[[str], Awaitable[dict[str, Any]]]          # module_id -> counts


@dataclass
class OrchestratorDeps:
    store: RunStore
    resolve: Stage
    fill: Stage
    build: Stage
    review: Callable[[], Awaitable[ReviewRecord]]
    eager_modules: int | None = None            # None = the limits file's `run.eager_modules`; modules after the first N wait for the learner


class RunState(TypedDict, total=False):
    modules: list[str]
    index: int
    totals: dict[str, int]
    stages: dict[str, dict[str, Any]]
    modules_done: int
    modules_skipped: int
    review: dict[str, Any]


def _add(state: RunState, counts: dict[str, Any]) -> dict[str, int]:
    totals = dict(state.get("totals", {}))
    for key in SUMMED:
        if isinstance(counts.get(key), int):
            totals[key] = totals.get(key, 0) + counts[key]
    return totals


async def run_roadmap(deps: OrchestratorDeps, *, roadmap_id: str, user_id: str, only_module: str | None = None,
                      on_stage: Callable[[str], Awaitable[None]] | None = None) -> dict[str, Any]:
    """`only_module` = prepare exactly that module on demand (the learner pressed "Prepare this module"): no eager limit, no review."""
    async def stage(name: str) -> None:
        if on_stage:
            await on_stage(name)

    everything = await deps.store.module_ids(roadmap_id, user_id)
    if not everything:
        raise LookupError("This roadmap has no modules yet: plan it first (POST /roadmaps).")
    eager = deps.eager_modules if deps.eager_modules is not None else get_limits().run.eager_modules
    if only_module is not None:
        if only_module not in everything:
            raise LookupError("That module is not part of this roadmap.")
        modules = [only_module]
    else:
        modules = everything[:eager]        # the rest resolve on demand when the learner opens them (shared transcript library + lazy resolution)
    total = len(modules)

    async def run_module(state: RunState) -> RunState:
        n = state["index"]
        module_id = state["modules"][n]
        label = f"module {n + 1}/{total}"
        progress = await deps.store.module_progress(roadmap_id, module_id)
        stages, totals = dict(state.get("stages", {})), state.get("totals", {})
        if progress.resolved_all and progress.built_all:
            log.info("%s already built: skipped", label)
            return {"index": n + 1, "modules_skipped": state.get("modules_skipped", 0) + 1}
        for name, call in (("resolve", deps.resolve), ("fill", deps.fill), ("build", deps.build)):
            if name == "resolve" and progress.resolved_all:
                continue                                           # resolved before a restart: skip the (cached but slow) pass
            await stage(f"{label}: {'resolving' if name == 'resolve' else 'filling gaps' if name == 'fill' else 'building path'}")
            counts = await call(module_id)
            stages[f"{module_id}:{name}"] = {k: v for k, v in counts.items() if isinstance(v, (int, str))}
            totals = _add({"totals": totals}, counts)
        return {"index": n + 1, "stages": stages, "totals": totals, "modules_done": state.get("modules_done", 0) + 1}

    async def review(state: RunState) -> RunState:
        if await deps.store.is_reviewed(roadmap_id):
            return {"review": {"skipped": 1}}
        await stage("reviewing")
        record = await deps.review()
        return {"review": {"rounds": len(record.rounds), "known_gaps": len(record.known_gaps)}}

    def more(state: RunState) -> str:
        return "module" if state["index"] < total else ("end" if only_module is not None else "review")

    graph = StateGraph(RunState)
    graph.add_node("module", run_module)
    graph.add_node("review", review)
    graph.add_conditional_edges(START, lambda s: "module", {"module": "module"})
    graph.add_conditional_edges("module", more, {"module": "module", "review": "review", "end": END})
    graph.add_edge("review", END)
    final = await graph.compile().ainvoke({"modules": modules, "index": 0, "totals": {}, "stages": {}, "modules_done": 0, "modules_skipped": 0})

    review_info, totals = final.get("review", {}), final.get("totals", {})
    return {"modules": len(everything), "modules_deferred": len(everything) - total, "modules_done": final.get("modules_done", 0), "modules_skipped": final.get("modules_skipped", 0),
            "review_skipped": review_info.get("skipped", 0), "review_rounds": review_info.get("rounds", 0),
            "known_gaps": review_info.get("known_gaps", 0), **final.get("totals", {}),
            "educator_veto_rate_percent": round(100 * totals.get("educator_vetoes", 0) / totals["educator_segments_reviewed"]) if totals.get("educator_segments_reviewed") else 0}
