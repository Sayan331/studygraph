"""Plans a subject as areas, topics, links, and study text."""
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
from app.algorithms import plan_editor, planner
from app.algorithms.toposort import topological_order
from app.ingestion.embedder import Embedder
from app.limits import get_limits
from app.llm import gateway
from app.llm.gateway import LLMError, RetrySlot, details_tier_for, load_models, planner_tier_for
from app.llm.structured import generate_structured
from app.schemas.graph import Concept, ConceptDetail, MarketSnapshot, Module
from app.schemas.planner import (
    AreaList, CourseList, Editor, Needs, PlanArea, PlannedGraph, PlannedOutline, PriorityPicks, SameLessons, StarterTopicList, TopicList, details_for,
    picks_for,
)
from app.schemas.profile import Intake, LearnerProfile

log = logging.getLogger("studygraph.planner")

NAME = "areas"
SOURCE = "model only"
ALONE_KINDS = {"unavailable", "rate_limit", "connection", "other"}     # Retry eligible failures once outside the parallel batch.
LIGHT_HINTS = {"cheapest", "low cost"}
THINKING_MAX_TOKENS = 16000
EDITOR_MAX_TOKENS = 24000

Save = Callable[[dict[str, Any], dict[str, int]], Awaitable[None]]
Checkpoint = Callable[[architect.ArchitectProgress, list[str], dict[str, tuple[str, int]]], Awaitable[None]]


@dataclass
class Plan:
    graph: PlannedGraph | None                         # None when notes are skipped.
    order: list[str]
    priorities: dict[str, tuple[str, int]]
    record: dict[str, Any]
    outline: PlannedOutline | None = None


@contextmanager
def step(label: str) -> Iterator[None]:
    """Add the step label to planner errors."""
    try:
        yield
    except LLMError as err:
        raise LLMError(f"Planning stopped at the step '{label}'. Finished steps are saved, and Retry continues from there. Cause: {err}",
                       err.kind, retry_after=err.retry_after, status=err.status) from None


def is_light(provider: str, model: str) -> bool:
    """Check the model's cost hint."""
    entry = next((e for e in load_models().get(provider, {}).get("allowed", []) if e["model"] == model), None)
    return entry is None or entry.get("cost_hint") in LIGHT_HINTS


def is_basic(provider: str, model: str) -> bool:
    return is_light(provider, model) and model != gateway.resolve_model(provider, "strong")


def _step_basic(value: dict[str, Any]) -> bool:
    return value.get("basic", bool(value.get("fell_back")))


def _say(key: str, value: dict[str, Any], *, reused: bool = False) -> None:
    model, failure = value.get("model", "unknown"), value.get("fell_back")
    note = " (saved earlier, reused)" if reused else ""
    if failure:
        log.warning("planner step %s: FELL BACK to %s, the strong model gave no answer (%s)%s", key, model, failure, note)
    else:
        log.info("planner step %s: answered by %s%s", key, model, note)


class _Planner:
    def __init__(self, provider: str, api_key: str, saved: dict[str, Any], save: Save, *, light_only: bool = False) -> None:
        self.provider, self.api_key, self.save = provider, api_key, save
        self.light_only = light_only
        self.saved = dict(saved)
        self.limits = get_limits().planner
        self.counts: dict[str, int] = {}

    async def keep(self, patch: dict[str, Any]) -> None:
        self.saved.update(patch)
        await self.save(patch, dict(self.counts))

    async def ask(self, schema: type[BaseModel], *, system: str, user: str, max_tokens: int, **settings) -> dict[str, Any]:
        settings = {"tier": "cheap", "patience": "background", "timeout": self.limits.call_timeout_seconds,
                    "attempts": self.limits.step_attempts} | settings
        result = await generate_structured(schema, provider=self.provider, api_key=self.api_key, system=system, user=user,
                                           max_tokens=max_tokens, **settings)
        model = result.calls[-1].model
        return result.value.model_dump(mode="json") | {"model": model, "basic": is_basic(self.provider, model)}

    async def answer(self, key: str, label: str, schema: type[BaseModel], *, system: str, user: str, max_tokens: int,
                     **settings) -> dict[str, Any]:
        if key in self.saved:
            _say(key, self.saved[key], reused=True)
        else:
            with step(label):
                value = await self.ask(schema, system=system, user=user, max_tokens=max_tokens, **settings)
            _say(key, value)
            await self.keep({key: value})
        return self.saved[key]

    def thinking(self, tier: str) -> dict[str, Any]:
        return {"tier": tier, "thinking": "medium", "timeout": self.limits.writing_timeout_seconds}

    async def strong_answer(self, key: str, label: str, schema: type[BaseModel], *, system: str, user: str,
                            max_tokens: int) -> dict[str, Any]:
        if key in self.saved:
            _say(key, self.saved[key], reused=True)
            return self.saved[key]
        failure = None
        with step(label):
            light_path = gateway.same_model(self.provider) and gateway.resolve_model(self.provider, "strong") != gateway.GEMINI_HELIUM
            if self.limits.strong_try_seconds and not self.light_only and not light_path:
                try:
                    value = await self.ask(schema, system=system, user=user, max_tokens=max_tokens, tier="strong", thinking="medium",
                                           patience="strong_step", attempts=1, timeout=self.limits.strong_try_seconds,
                                           retry_waits=list(gateway.BACKOFF_SECONDS["strong_step"]))     # Share the retry budget with JSON repair.
                except LLMError as err:
                    if err.kind == "auth":
                        raise
                    failure = err.kind
                    log.warning("planner step %s: the strong model failed (%s), asking the light one", key, failure)
                else:
                    _say(key, value)
                    await self.keep({key: value})
                    return value
            value = await self.ask(schema, system=system, user=user, max_tokens=max_tokens, **self.thinking("cheap"))
        if failure:
            value["fell_back"] = failure
        _say(key, value)
        await self.keep({key: value})
        return value


async def _each(items: list, work: Callable[[Any], Awaitable[None]]) -> None:
    """Run items concurrently and retry selected provider failures alone."""
    gate = asyncio.Semaphore(architect.DETAIL_CONCURRENCY)
    halted: list[Exception] = []

    async def one(item) -> None:
        async with RetrySlot(gate):             # Retry waits release the slot for another call.
            if halted:
                raise halted[0]                 # Stop after a non-provider failure.
            try:
                await work(item)
            except LLMError:
                raise
            except Exception as err:
                halted.append(err)
                raise

    outcomes = await asyncio.gather(*(one(item) for item in items), return_exceptions=True)
    failure: LLMError | None = None
    for item, outcome in zip(items, outcomes):
        if outcome is None:
            continue
        if not isinstance(outcome, LLMError):
            raise outcome                       # Propagate non-provider failures.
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
    batches = []
    for module in outline.modules:
        missing = [c.slug for c in outline.concepts if c.module == module.slug and c.slug not in done]
        batches += [(module, missing[i:i + size]) for i in range(0, len(missing), size)]
    return batches


def text_context(intake: Intake, profile: LearnerProfile, market: MarketSnapshot, outline: PlannedOutline, order: list[str]) -> str:
    context = architect._context(intake, profile, market)
    titles = {c.slug: c.title for c in outline.concepts}
    ordered = "\n".join(f"{n}. {titles[slug]}" for n, slug in enumerate(order, start=1))
    return f"{context}\n<outline>\n{outline.model_dump_json()}\n</outline>\n<study_order>\n{ordered}\n</study_order>"


async def text_batch(p: "_Planner", base: str, module: Module, slugs: list[str]) -> dict[str, dict[str, Any]]:
    """Write study text for a batch of concepts."""
    user = f"{base}\n<module>{module.slug}: {module.title}</module>\n<module_concepts>{json.dumps(slugs)}</module_concepts>"
    with step(f"the study text of {module.title}"):
        value = await p.ask(details_for(slugs), system=system_prompt("details"), user=user, max_tokens=architect.DETAILS_MAX_TOKENS,
                            tier=details_tier_for(p.provider), thinking="medium", timeout=300)
    _say(f"study text of {module.slug}", value)
    return {d["slug"]: d | {"model": value["model"], "basic": value["basic"]} for d in value["concepts"] if d["slug"] in slugs}


def writer(provider: str, api_key: str) -> "_Planner":
    """Create a study text writer without progress persistence."""
    async def nothing(_patch: dict[str, Any], _numbers: dict[str, int]) -> None:
        return None

    return _Planner(provider, api_key, {}, nothing)


async def _study_text(p: _Planner, intake: Intake, profile: LearnerProfile, market: MarketSnapshot, outline: PlannedOutline,
                      order: list[str], priorities: dict[str, tuple[str, int]], checkpoint: Checkpoint) -> dict[str, ConceptDetail]:
    limits = p.limits
    details = {key.removeprefix("detail."): ConceptDetail.model_validate(value)
               for key, value in p.saved.items() if key.startswith("detail.")}
    if details:
        log.info("planner step study text: %d concepts saved earlier, reused (%s)", len(details),
                 ", ".join(sorted({p.saved[f"detail.{slug}"].get("model", "unknown") for slug in details})))

    def numbers() -> dict[str, int]:
        done = sum(all(c.slug in details for c in outline.concepts if c.module == m.slug) for m in outline.modules)
        return {"concepts": len(outline.concepts), "modules": len(outline.modules), "modules_done": done}

    async def keep_point() -> None:
        await checkpoint(architect.ArchitectProgress(outline=outline, details=dict(details)), order, priorities)

    p.counts = numbers()
    await keep_point()
    base = text_context(intake, profile, market, outline, order)

    async def text_of(batch: tuple[Module, list[str]]) -> None:
        module, slugs = batch
        testing_hooks.maybe_fail_module(outline.modules.index(module) + 1)      # Test-only failure injection.
        written = await text_batch(p, base, module, slugs)
        details.update({slug: ConceptDetail.model_validate(d) for slug, d in written.items()})
        p.counts = numbers()
        await p.keep({f"detail.{slug}": d for slug, d in written.items()})
        await keep_point()

    await _each(_details_batches(outline, details, limits.details_batch), text_of)
    return details


async def join_repeats(p: _Planner, intake_text: str, areas: list[PlanArea], embedder: Embedder) -> plan_editor.Joined:
    """One question about topics of one area that may be the same lesson. If it fails, the plan stays as it is."""
    topics = planner.topics_of(areas)
    vectors = dict(zip((t.id for t in topics), await embedder.embed(planner.topic_texts(areas)), strict=True))
    pairs = plan_editor.nearest_pairs(areas, vectors, nearest=p.limits.same_lesson_nearest, at_least=p.limits.editor_repeat_similarity)
    if not pairs:
        return plan_editor.Joined()
    try:
        value = await p.answer("same_lesson", "joining repeated topics", SameLessons, system=system_prompt("same_lesson"),
                               user=f"{intake_text}\n{plan_editor.pairs_block(areas, pairs)}", max_tokens=16000)
    except LLMError as err:
        if err.kind == "auth":
            raise
        log.warning("planner: repeated topics were not joined (%s), the plan stays as it is", err.kind)
        return plan_editor.Joined(asked=len(pairs), failed=err.kind)
    joined = plan_editor.merge_same_lessons(areas, pairs, SameLessons.model_validate(value), p.limits)
    for text in joined.refused:
        log.info("planner same lesson, refused: %s", text)
    return joined


async def build_plan(
    intake: Intake, profile: LearnerProfile, market: MarketSnapshot, *, provider: str, api_key: str, saved: dict[str, Any], save: Save,
    embedder: Embedder, checkpoint: Checkpoint, notes: bool = True, light_only: bool = False,
) -> Plan:
    p = _Planner(provider, api_key, saved, save, light_only=light_only)
    limits = p.limits
    minutes = get_limits().study_time.planned_minutes
    subject = ", ".join(intake.topics)
    intake_text = planner.intake_block(
        subject, goal=intake.goal, target_role=intake.target_role, start=[f"{level.domain}: {level.level}" for level in profile.levels],
        known=[*intake.known_topics, *profile.known_concepts])

    start, beginner = planner.learner_start(profile.levels, intake)
    intake_text = planner.intake_block(subject, goal=intake.goal, target_role=intake.target_role, start=start,
                                       known=[*intake.known_topics, *profile.known_concepts])
    starter_areas, starter_limit = ((limits.beginner_starter_areas, limits.beginner_starter_topics) if beginner
                                    else (limits.starter_areas, limits.starter_topics))
    listed = AreaList.model_validate(await p.strong_answer(
        "areas", "the areas", AreaList, system=system_prompt("areas", beginner=beginner), user=intake_text, max_tokens=THINKING_MAX_TOKENS))
    headings = planner.numbered_headings(listed.course)
    areas = planner.build_areas(listed.areas, max_starters=starter_areas)
    if len(areas) < len(listed.areas):
        log.info("planner: %d areas refused or joined (equal names, or more starter areas than allowed)", len(listed.areas) - len(areas))
    homeless = planner.claim_headings(areas, headings)
    if homeless:
        targets = [a for a in areas if a.kind == "subject"]
        vectors = await embedder.embed([headings[n] for n in homeless] + [f"{a.name}: {a.line}" for a in targets])
        planner.house_headings(areas, homeless, vectors[:len(homeless)], vectors[len(homeless):])
        log.info("planner: %d standard parts had no area and were given the closest one", len(homeless))
    home_of = {n: a.name for a in areas for n in a.covers}

    def covers(area: PlanArea) -> str:
        return "; ".join(headings[n] for n in area.covers)

    every = "\n".join(f"- {a.name}: {a.line}" + (f" Headings: {covers(a)}" if a.covers else "") for a in areas)
    p.counts = {"areas": len(areas), "areas_done": sum(f"topics.{a.id}" in p.saved for a in areas)}
    writing = p.thinking(planner_tier_for(provider))

    async def area_lists(wanted: list[PlanArea], step_key: str, label: str, request: Callable, counter: str) -> dict[str, list]:
        """Ask for a list for each area."""
        async def one(area) -> None:
            schema, system, user = request(area)
            with step(label.format(area.name)):
                value = await p.ask(schema, system=system, user=user, max_tokens=THINKING_MAX_TOKENS, **writing)
            _say(f"{step_key}.{area.id}", value)
            p.counts[counter] += 1
            await p.keep({f"{step_key}.{area.id}": value})

        p.counts[counter] = sum(f"{step_key}.{a.id}" in p.saved for a in wanted)
        missing = []
        for area in wanted:
            if f"{step_key}.{area.id}" in p.saved:
                _say(f"{step_key}.{area.id}", p.saved[f"{step_key}.{area.id}"], reused=True)
            else:
                missing.append(area)
        await _each(missing, one)
        return {a.id: request(a)[0].model_validate(p.saved[f"{step_key}.{a.id}"]).topics for a in wanted}

    def topics_request(area):
        starter = area.kind == "starter"
        parts = "\n".join(f"- {headings[n]}" for n in area.covers) or "(none)"
        user = f"{intake_text}\n<areas>\n{every}\n</areas>\n<area>\n{area.name}: {area.line}\n</area>\n<headings>\n{parts}\n</headings>"
        return StarterTopicList if starter else TopicList, system_prompt("topics", starter=starter, beginner=beginner), user

    def course_request(area):
        # The second list sees only the area name to avoid copying its first list.
        others = "\n".join(f"- {a.name}: {a.line}" for a in areas if a.id != area.id)
        user = f"{intake_text}\n<other_areas>\n{others}\n</other_areas>\n<area>\n{area.name}\n</area>"
        return CourseList, system_prompt("course_list"), user

    own = await area_lists(areas, "topics", "the topics of {}", topics_request, "areas_done")
    second = await area_lists([a for a in areas if a.kind == "subject"], "second", "the second list of {}", course_request, "areas_checked")
    for area in areas:
        if area.kind == "starter":
            if len(own[area.id]) > starter_limit:
                log.info("planner: %d topics of the starter area %s refused (at most %d)", len(own[area.id]) - starter_limit, area.name,
                         starter_limit)
            own[area.id] = planner.starter_topics(own[area.id], starter_limit)
    repeats = planner.add_topics(areas, [own[a.id] for a in areas])
    repeats += planner.add_topics(areas, [second.get(a.id, []) for a in areas], second=True)
    added = sum(t.from_second for t in planner.topics_of(areas))
    vectors = await embedder.embed(planner.topic_texts(areas))
    vector_of = dict(zip((t.id for t in planner.topics_of(areas)), vectors, strict=True))
    planner.place_added(areas, [vector_of[t.id] for t in planner.topics_of(areas)])

    if any(t.level == "foundation" for t in planner.topics_of(areas)):
        value = await p.answer("links", "linking the areas", Needs, system=system_prompt("links"), user=planner.links_block(areas),
                               max_tokens=16000)
        planner.apply_links(areas, Needs.model_validate(value).topics)

    user = f"{intake_text}\n{plan_editor.headings_block(headings)}\n{plan_editor.plan_block(areas)}"
    value = await p.strong_answer("editor", "the final editor", Editor, system=system_prompt("editor"), user=user,
                                  max_tokens=EDITOR_MAX_TOKENS)
    changes = plan_editor.apply_editor(areas, Editor.model_validate(value), vector_of, limits, starter_limit=starter_limit)
    for text in changes.refused:
        log.info("planner editor, refused: %s", text)

    subject_ids = [t.id for a in areas if a.kind != "starter" for t in a.topics]
    groups = planner.make_groups(subject_ids, rounds=limits.priority_rounds, size=limits.priority_group_size)
    names = list(groups)
    picks = []
    for number, first in enumerate(range(0, len(names), limits.priority_groups_per_call), start=1):
        batch = {g: groups[g] for g in names[first:first + limits.priority_groups_per_call]}
        value = await p.answer(f"priority.{number}", "ranking the topics", picks_for(batch), system=system_prompt("priority"),
                               user=f"{intake_text}\n{planner.groups_block(areas, batch)}", max_tokens=8000)
        picks += PriorityPicks.model_validate(value).groups
    planner.set_priority(areas, picks, must_share=limits.must_know_share)
    joined = await join_repeats(p, intake_text, areas, embedder)          # after ranking: the kept topic takes the higher mark
    changes.covered = {n: list(dict.fromkeys(joined.now(i) for i in ids)) for n, ids in changes.covered.items()}

    fitted, left_out = planner.fit_to_hours(areas, max_hours=limits.interview_ready_hours, minutes_by_level=minutes,
                                            keep_needed_starters=beginner)
    outline, topic_of = planner.to_outline(fitted, minutes_by_level=minutes)
    position = {c.slug: n for n, c in enumerate(outline.concepts)}
    order = topological_order(list(position), architect.prerequisite_pairs(outline), priority=lambda slug: (position[slug],))
    priorities = {slug: ("must" if t.must_know else "good" if t.needed_first else "optional", t.rank) for slug, t in topic_of.items()}

    details: dict[str, ConceptDetail] = {}
    if notes:
        details = await _study_text(p, intake, profile, market, outline, order, priorities, checkpoint)

    graph = PlannedGraph(
        modules=outline.modules, edges=outline.edges,
        concepts=[Concept(slug=c.slug, title=c.title, module=c.module, level=c.level, est_minutes=c.est_minutes,
                          market_weight=c.market_weight, **details[c.slug].model_dump(exclude={"slug"})) for c in outline.concepts]
    ) if notes else None
    answers = {key: value for key, value in p.saved.items() if isinstance(value, dict) and "model" in value}
    writers = [value for key, value in answers.items() if key.startswith(("topics.", "second."))]
    basic = _step_basic(answers["areas"]) or _step_basic(answers["editor"])
    if planner_tier_for(provider) == "strong":
        basic = basic or any(_step_basic(value) for value in writers)
    added_by_editor = {a.name: [t.name for t in a.topics if t.from_editor] for a in areas}
    heading_report = plan_editor.coverage(headings, areas, changes.covered, home_of, added_by_editor, {t.id for t in left_out})
    for part in heading_report["missing"]:
        log.warning("planner: no topic is named for the standard part %d '%s' of the area %s", part["n"], part["heading"], part["area"])
    record = {
        "source": SOURCE,
        "areas_model": answers["areas"]["model"],
        "editor_model": answers["editor"]["model"],
        "topics_models": sorted({value["model"] for value in writers}),
        "models": {key: value["model"] for key, value in answers.items()},
        "fallbacks": {key: value["fell_back"] for key, value in answers.items() if value.get("fell_back")},
        "basic": basic,
        "usual_background": listed.usual_background,
        "headings": heading_report,
        "editor": changes.record(),
        "same_lesson": joined.record(),
        "interview_ready_hours": limits.interview_ready_hours,
        "planned_minutes": planner.planned_minutes(fitted, minutes),
        "complete_minutes": planner.planned_minutes(areas, minutes),
        "complete_map": [a.model_dump(mode="json") for a in areas],
        "left_out": [t.id for t in left_out],
    }
    log.info("plan of %s: %d repeated topics joined of %d pairs asked", subject, len(joined.merges), joined.asked)
    log.info("plan of %s: %d concepts (%d left out), %d equal names removed, %d added from the second list; editor: %d repeats and %d "
             "off-subject removed, %d added, %d refused; %d standard parts without a topic; fall-backs: %s",
             subject, len(outline.concepts), len(left_out), len(repeats), added, len(changes.repeats), len(changes.off_subject),
             len(changes.added), len(changes.refused), len(heading_report["missing"]), record["fallbacks"] or "none")
    return Plan(graph=graph, order=order, priorities=priorities, record=record, outline=outline)
