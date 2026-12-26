"""
area_planner.py - plans one subject area by area: the model calls, in order, around the code in algorithms/planner.py.

Why this file exists:
- The single-reply planner (architect.py) cannot hold a broad subject and nothing checks it for gaps. Here the model answers many small
  questions: which areas, the topics of each area, a second list of each area written without seeing the first, which pairs are one lesson,
  what matters most, which area needs which,
  and finally the study text of each module. Code does the rest (names, ids, order, priority limit, size).
- Steps, in order: areas, topics per area, second list per area, merge, priority, links between areas, size, module text.

How a stop is survived:
- Every answer is saved as soon as it arrives, under one key per step (`areas`, `topics.a1`, `second.a1`, `merge.1`, `priority.1`,
  `links`, `detail.<slug>`). Beside the answers only the list of pairs to compare is saved (`merge.pairs`). Everything between two calls is
  code with the same result every time, so a retry
  replays the saved answers and asks only for the missing ones.
- A wrong or cut-off answer is asked for again a set number of times (limits.yaml `planner.step_attempts`), then the job fails and names
  the step. Nothing is filled in from a bad answer.

Things a beginner may find surprising:
- One plan covers ONE subject; a form with several topics is planned as one subject with a joined name.
- The second list is never shown the first one: a checker that reads a plan tends to find it complete.
- The links are asked for after the priority picks, but applied before must-know is decided, so that what a must-know topic needs is must-know too.
- Topic lists and merging use the provider's `planner_tier` (models.yaml) with thinking on.
- `graph` is the interview-ready plan (at most so many hours); the complete map is kept in `record`.
"""
import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app import testing_hooks
from app.agents import architect
from app.agents.planner_prompts import system_prompt
from app.algorithms import planner
from app.algorithms.toposort import topological_order
from app.ingestion.embedder import Embedder
from app.limits import get_limits
from app.llm.gateway import LLMError, RetrySlot, details_tier_for, load_models, planner_tier_for
from app.llm.structured import generate_structured
from app.schemas.graph import Concept, ConceptDetail, MarketSnapshot, Module
from app.schemas.planner import (
    AreaList, CourseList, Needs, Pair, PairList, PlannedGraph, PlannedOutline, PriorityPicks, TopicList, details_for, pair_list_for,
    picks_for,
)
from app.schemas.profile import Intake, LearnerProfile

log = logging.getLogger("studygraph.planner")

NAME = "areas"                 # written into roadmaps.plan when this planner starts a job, so a retry uses it again
SOURCE = "model only"          # no source outside the model checked the topics
ALONE_KINDS = {"unavailable", "rate_limit", "connection", "other"}     # worth one more try after the parallel calls are over
LIGHT_HINTS = {"cheapest", "low cost"}
THINKING_MAX_TOKENS = 16000    # room for an answer where the model thinks first: the hidden thinking counts against it

Save = Callable[[dict[str, Any], dict[str, int]], Awaitable[None]]      # (finished steps, progress numbers for the screen)
Checkpoint = Callable[[architect.ArchitectProgress, list[str], dict[str, tuple[str, int]]], Awaitable[None]]


@dataclass
class Plan:
    graph: PlannedGraph
    order: list[str]                                   # concept slugs, first to last
    priorities: dict[str, tuple[str, int]]             # slug -> ("must" | "good" = needed first | "optional", rank in the whole subject)
    record: dict[str, Any]                             # about the finished plan, saved in roadmaps.plan


@contextmanager
def step(label: str) -> Iterator[None]:
    """Name the step in a failure, keeping the error's kind."""
    try:
        yield
    except LLMError as err:
        raise LLMError(f"Planning stopped at the step '{label}'. Finished steps are saved, and Retry continues from there. Cause: {err}",
                       err.kind, retry_after=err.retry_after, status=err.status) from None


def is_light(provider: str, model: str) -> bool:
    """True for a provider's cheaper models (and for one that models.yaml does not know): a plan they wrote is labelled "basic"."""
    entry = next((e for e in load_models().get(provider, {}).get("allowed", []) if e["model"] == model), None)
    return entry is None or entry.get("cost_hint") in LIGHT_HINTS


class _Planner:
    def __init__(self, provider: str, api_key: str, saved: dict[str, Any], save: Save) -> None:
        self.provider, self.api_key, self.save = provider, api_key, save
        self.saved = dict(saved)
        self.limits = get_limits().planner
        self.counts: dict[str, int] = {}

    async def keep(self, patch: dict[str, Any]) -> None:
        self.saved.update(patch)
        await self.save(patch, dict(self.counts))

    async def ask(self, schema: type[BaseModel], *, system: str, user: str, max_tokens: int, **settings) -> dict[str, Any]:
        """One schema-checked answer, with the model that wrote it."""
        settings = {"tier": "cheap", "patience": "background", "timeout": self.limits.call_timeout_seconds,
                    "attempts": self.limits.step_attempts} | settings
        result = await generate_structured(schema, provider=self.provider, api_key=self.api_key, system=system, user=user,
                                           max_tokens=max_tokens, **settings)
        return result.value.model_dump(mode="json") | {"model": result.calls[-1].model}

    async def answer(self, key: str, label: str, schema: type[BaseModel], *, system: str, user: str, max_tokens: int,
                     **settings) -> dict[str, Any]:
        """The saved answer of this step, or a new one that is saved before anything else happens."""
        if key not in self.saved:
            with step(label):
                value = await self.ask(schema, system=system, user=user, max_tokens=max_tokens, **settings)
            await self.keep({key: value})
        return self.saved[key]

    def thinking(self, tier: str) -> dict[str, Any]:
        """The settings of a call where the model should think before it answers."""
        return {"tier": tier, "thinking": "medium", "timeout": self.limits.writing_timeout_seconds}

    async def areas(self, intake_text: str) -> dict[str, Any]:
        """The strong model gets one quick try at the areas; the plan never depends on it."""
        system = system_prompt("areas")
        if "areas" not in self.saved and self.limits.strong_try_seconds:
            try:
                value = await self.ask(AreaList, system=system, user=intake_text, max_tokens=8000, tier="strong", patience="once",
                                       attempts=1, timeout=self.limits.strong_try_seconds)
            except LLMError as err:
                if err.kind == "auth":
                    with step("the areas"):
                        raise
                log.info("the strong model did not give the areas (%s), asking the light one", err.kind)
            else:
                await self.keep({"areas": value})
        return await self.answer("areas", "the areas", AreaList, system=system, user=intake_text, max_tokens=4000)


async def _each(items: list, work: Callable[[Any], Awaitable[None]]) -> None:
    """Run `work` for every item, a few at a time. Every item gets its turn even if another fails; one that met a busy provider gets one
    more try alone. Then the last failure is raised."""
    gate = asyncio.Semaphore(architect.DETAIL_CONCURRENCY)

    async def one(item) -> None:
        async with RetrySlot(gate):             # a call that is only waiting to retry lets another one start
            await work(item)

    outcomes = await asyncio.gather(*(one(item) for item in items), return_exceptions=True)
    failure: LLMError | None = None
    for item, outcome in zip(items, outcomes):
        if outcome is None:
            continue
        if not isinstance(outcome, LLMError):
            raise outcome                       # not the provider: a real fault, or the job being stopped
        if outcome.kind in ALONE_KINDS:
            try:
                await work(item)
                continue
            except LLMError as err:
                outcome = err
        failure = outcome
    if failure:
        raise failure


def _details_batches(outline: PlannedOutline, done: dict[str, ConceptDetail], size: int) -> list[tuple[Module, list[str]]]:
    """(module, concept slugs still without text), at most `size` slugs in each."""
    batches = []
    for module in outline.modules:
        missing = [c.slug for c in outline.concepts if c.module == module.slug and c.slug not in done]
        batches += [(module, missing[i:i + size]) for i in range(0, len(missing), size)]
    return batches


async def build_plan(
    intake: Intake, profile: LearnerProfile, market: MarketSnapshot, *, provider: str, api_key: str, saved: dict[str, Any], save: Save,
    embedder: Embedder, checkpoint: Checkpoint,
) -> Plan:
    """Plan one subject. `saved` = the steps already in roadmaps.plan. Raises LLMError naming the step that could not be done."""
    p = _Planner(provider, api_key, saved, save)
    limits = p.limits
    minutes = get_limits().study_time.planned_minutes
    subject = ", ".join(intake.topics)
    intake_text = planner.intake_block(
        subject, goal=intake.goal, target_role=intake.target_role, start=[f"{level.domain}: {level.level}" for level in profile.levels],
        known=[*intake.known_topics, *profile.known_concepts])

    # 1. areas, then the topics of each area
    areas = planner.build_areas(AreaList.model_validate(await p.areas(intake_text)).areas)
    every = "\n".join(f"- {a.name}: {a.line}" for a in areas)
    p.counts = {"areas": len(areas), "areas_done": sum(f"topics.{a.id}" in p.saved for a in areas)}

    writing = p.thinking(planner_tier_for(provider))

    async def area_lists(step_key: str, label: str, schema: type[BaseModel], prompt: str, user_of: Callable, counter: str) -> list:
        """One answer for every area, a few at a time. Returns the answers in the order of the areas."""
        async def one(area) -> None:
            with step(label.format(area.name)):
                value = await p.ask(schema, system=system_prompt(prompt), user=user_of(area), max_tokens=THINKING_MAX_TOKENS, **writing)
            p.counts[counter] += 1
            await p.keep({f"{step_key}.{area.id}": value})

        p.counts[counter] = sum(f"{step_key}.{a.id}" in p.saved for a in areas)
        await _each([a for a in areas if f"{step_key}.{a.id}" not in p.saved], one)
        return [schema.model_validate(p.saved[f"{step_key}.{a.id}"]).topics for a in areas]

    def topics_message(area) -> str:
        return f"{intake_text}\n<areas>\n{every}\n</areas>\n<area>\n{area.name}: {area.line}\n</area>"

    def course_message(area) -> str:
        """Nothing about the plan so far, and only the NAME of this area: its one-line description would be read as the whole list."""
        others = "\n".join(f"- {a.name}: {a.line}" for a in areas if a.id != area.id)
        return f"{intake_text}\n<other_areas>\n{others}\n</other_areas>\n<area>\n{area.name}\n</area>"

    own = await area_lists("topics", "the topics of {}", TopicList, "topics", topics_message, "areas_done")

    # 2. a second list per area, written without seeing the first: whatever it names that the plan does not is added
    second = await area_lists("second", "the second list of {}", CourseList, "course_list", course_message, "areas_checked")
    repeats = planner.add_topics(areas, own)
    repeats += planner.add_topics(areas, second, second=True)
    added = sum(t.from_second for t in planner.topics_of(areas))
    vectors = await embedder.embed(planner.pair_texts(areas))
    vector_of = dict(zip((t.id for t in planner.topics_of(areas)), vectors, strict=True))
    planner.place_added(areas, vectors)

    # 3. pairs that may be one lesson: the list is saved first, then judged a batch at a time
    if "merge.pairs" not in p.saved:
        pairs = planner.nearest_pairs(areas, [vector_of[t.id] for t in planner.topics_of(areas)], neighbours=limits.merge_neighbours)
        await p.keep({"merge.pairs": {"pairs": [x.model_dump() for x in pairs]}})
    pairs = [Pair.model_validate(x) for x in p.saved["merge.pairs"]["pairs"]]
    verdicts = []
    for number, start in enumerate(range(0, len(pairs), limits.merge_pairs_per_call), start=1):
        batch = pairs[start:start + limits.merge_pairs_per_call]
        value = await p.answer(f"merge.{number}", "removing repeated topics", pair_list_for({x.pair for x in batch}),
                               system=system_prompt("merge"), user=planner.pairs_block(areas, batch), max_tokens=THINKING_MAX_TOKENS,
                               **p.thinking("cheap"))
        verdicts += PairList.model_validate(value).pairs
    merged, refused = planner.apply_merge(areas, pairs, verdicts)

    # 4. which topics matter most: picks from small groups, a few dozen groups per request
    groups = planner.make_groups([t.id for t in planner.topics_of(areas)], rounds=limits.priority_rounds, size=limits.priority_group_size)
    names = list(groups)
    picks = []
    for number, start in enumerate(range(0, len(names), limits.priority_groups_per_call), start=1):
        batch = {g: groups[g] for g in names[start:start + limits.priority_groups_per_call]}
        value = await p.answer(f"priority.{number}", "ranking the topics", picks_for(batch), system=system_prompt("priority"),
                               user=f"{intake_text}\n{planner.groups_block(areas, batch)}", max_tokens=8000)
        picks += PriorityPicks.model_validate(value).groups

    # 5. which later topics need a foundation topic of another area
    if any(t.level == "foundation" for t in planner.topics_of(areas)):
        value = await p.answer("links", "linking the areas", Needs, system=system_prompt("links"), user=planner.links_block(areas),
                               max_tokens=16000)
        planner.apply_links(areas, Needs.model_validate(value).topics)
    planner.set_priority(areas, picks, must_share=limits.must_know_share)

    # 6. size, and the graph the rest of the app knows
    fitted, left_out = planner.fit_to_hours(areas, max_hours=limits.interview_ready_hours, minutes_by_level=minutes)
    outline, topic_of = planner.to_outline(fitted, minutes_by_level=minutes)
    position = {c.slug: n for n, c in enumerate(outline.concepts)}
    order = topological_order(list(position), architect.prerequisite_pairs(outline), priority=lambda slug: (position[slug],))
    priorities = {slug: ("must" if t.must_know else "good" if t.needed_first else "optional", t.rank) for slug, t in topic_of.items()}

    # 7. the study text, at most `details_batch` concepts per request
    details = {key.removeprefix("detail."): ConceptDetail.model_validate(value)
               for key, value in p.saved.items() if key.startswith("detail.")}

    def numbers() -> dict[str, int]:
        done = sum(all(c.slug in details for c in outline.concepts if c.module == m.slug) for m in outline.modules)
        return {"concepts": len(outline.concepts), "modules": len(outline.modules), "modules_done": done}

    async def keep_point() -> None:
        await checkpoint(architect.ArchitectProgress(outline=outline, details=dict(details)), order, priorities)

    p.counts = numbers()
    await keep_point()
    context = architect._context(intake, profile, market)          # the same learner description the single-reply planner sends
    titles = {c.slug: c.title for c in outline.concepts}
    ordered = "\n".join(f"{n}. {titles[slug]}" for n, slug in enumerate(order, start=1))
    base = f"{context}\n<outline>\n{outline.model_dump_json()}\n</outline>\n<study_order>\n{ordered}\n</study_order>"

    async def text_of(batch: tuple[Module, list[str]]) -> None:
        module, slugs = batch
        testing_hooks.maybe_fail_module(outline.modules.index(module) + 1)      # no-op unless the test variable is set
        user = f"{base}\n<module>{module.slug}: {module.title}</module>\n<module_concepts>{json.dumps(slugs)}</module_concepts>"
        with step(f"the study text of {module.title}"):
            value = await p.ask(details_for(slugs), system=system_prompt("details"), user=user, max_tokens=architect.DETAILS_MAX_TOKENS,
                                tier=details_tier_for(provider), thinking="medium", timeout=300)
        written = {d["slug"]: d for d in value["concepts"] if d["slug"] in slugs}
        details.update({slug: ConceptDetail.model_validate(d) for slug, d in written.items()})
        p.counts = numbers()
        await p.keep({f"detail.{slug}": d for slug, d in written.items()})
        await keep_point()

    await _each(_details_batches(outline, details, limits.details_batch), text_of)

    graph = PlannedGraph(
        modules=outline.modules, edges=outline.edges,
        concepts=[Concept(slug=c.slug, title=c.title, module=c.module, level=c.level, est_minutes=c.est_minutes,
                          market_weight=c.market_weight, **details[c.slug].model_dump(exclude={"slug"})) for c in outline.concepts])
    every_area = planner.build_areas(AreaList.model_validate(p.saved["areas"]).areas)         # `areas` may have lost one in the merge
    writers = [p.saved[f"{key}.{a.id}"]["model"] for key in ("topics", "second") for a in every_area]
    record = {
        "source": SOURCE,
        "areas_model": p.saved["areas"]["model"],
        "topics_models": sorted(set(writers)),
        "basic": any(is_light(provider, model) for model in writers),
        "interview_ready_hours": limits.interview_ready_hours,
        "planned_minutes": planner.planned_minutes(fitted, minutes),
        "complete_minutes": planner.planned_minutes(areas, minutes),
        "complete_map": [a.model_dump(mode="json") for a in areas],
        "left_out": [t.id for t in left_out],
    }
    log.info("plan of %s: %d concepts (%d left out), %d equal names removed, %d added from the second list, %d merged (%d refused)",
             subject, len(graph.concepts), len(left_out), len(repeats), added, len(merged), len(refused))
    return Plan(graph=graph, order=order, priorities=priorities, record=record)
