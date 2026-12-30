"""
area_planner.py - plans one subject area by area: the model calls, in order, around the code in algorithms/planner.py.

Why this file exists:
- The single-reply planner (architect.py) cannot hold a broad subject and nothing checks it for gaps. Here the model answers many small
  questions: the standard parts of the subject and its areas, the topics of each area, a second list of each area written without seeing the
  first, which topics later ones need, what a final editor would change, what matters most, and finally the study text of each module. Code
  does the rest (names, ids, order, limits on every change, priority, size).
- Steps, in order: areas, topics per area, second list per area, links, final editor, priority, size, module text.

How a stop is survived:
- Every answer is saved as soon as it arrives, under one key per step (`areas`, `topics.a1`, `second.a1`, `links`, `editor`, `priority.1`,
  `detail.<slug>`). Everything between two calls is code with the same result every time, so a retry replays the saved answers and asks only
  for the missing ones.
- A wrong or cut-off answer is asked for again a set number of times (limits.yaml `planner.step_attempts`), then the job fails and names
  the step. Nothing is filled in from a bad answer.

Which model answered:
- The areas and the final editor want the strong model: one answer, at most 3 more tries after "busy" replies and one repair of broken JSON.
  Without an answer (any failure but a rejected key) the light model writes it with thinking. That is a "fall-back": it is logged as a warning
  and saved with the answer and in the plan's record.
- Every step logs the model that really answered it, also when a retry reuses a saved answer.

Things a beginner may find surprising:
- One plan covers ONE subject; a form with several topics is planned as one subject with a joined name.
- The second list is never shown the first one: a checker that reads a plan tends to find it complete.
- The links are asked for before the final editor, so that the editor can also take out wrong ones.
- A starter area (refreshers before the subject) and the closing area of whole cases get no second list.
- Topic lists use the provider's `planner_tier` (models.yaml) with thinking on.
- `graph` is the interview-ready plan (at most so many hours); the complete map is kept in `record`.
- `notes=False` stops before step 7: the plan has its topics, links, order and priorities (`outline`) but no study text, which is written
  later. `light_only=True` never asks the strong model (the learner chose to go on without it).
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
from app.algorithms import plan_editor, planner
from app.algorithms.toposort import topological_order
from app.ingestion.embedder import Embedder
from app.limits import get_limits
from app.llm import gateway
from app.llm.gateway import LLMError, RetrySlot, details_tier_for, load_models, planner_tier_for
from app.llm.structured import generate_structured
from app.schemas.graph import Concept, ConceptDetail, MarketSnapshot, Module
from app.schemas.planner import (
    AreaList, CourseList, Editor, Needs, PlanArea, PlannedGraph, PlannedOutline, PriorityPicks, StarterTopicList, TopicList, details_for,
    picks_for,
)
from app.schemas.profile import Intake, LearnerProfile

log = logging.getLogger("studygraph.planner")

NAME = "areas"                 # written into roadmaps.plan when this planner starts a job, so a retry uses it again
SOURCE = "model only"          # no source outside the model checked the topics
ALONE_KINDS = {"unavailable", "rate_limit", "connection", "other"}     # worth one more try after the parallel calls are over
LIGHT_HINTS = {"cheapest", "low cost"}
THINKING_MAX_TOKENS = 16000    # room for an answer where the model thinks first: the hidden thinking counts against it
EDITOR_MAX_TOKENS = 24000      # the editor reads the whole plan and answers with several lists

Save = Callable[[dict[str, Any], dict[str, int]], Awaitable[None]]      # (finished steps, progress numbers for the screen)
Checkpoint = Callable[[architect.ArchitectProgress, list[str], dict[str, tuple[str, int]]], Awaitable[None]]


@dataclass
class Plan:
    graph: PlannedGraph | None                         # None when the study text was left out (`notes=False`)
    order: list[str]                                   # concept slugs, first to last
    priorities: dict[str, tuple[str, int]]             # slug -> ("must" | "good" = needed first | "optional", rank in the whole subject)
    record: dict[str, Any]                             # about the finished plan, saved in roadmaps.plan
    outline: PlannedOutline | None = None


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


def _say(key: str, value: dict[str, Any], *, reused: bool = False) -> None:
    """One log line per step with the model that really answered it; a warning when that was not the model asked for."""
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
        """One schema-checked answer, with the model that wrote it."""
        settings = {"tier": "cheap", "patience": "background", "timeout": self.limits.call_timeout_seconds,
                    "attempts": self.limits.step_attempts} | settings
        result = await generate_structured(schema, provider=self.provider, api_key=self.api_key, system=system, user=user,
                                           max_tokens=max_tokens, **settings)
        return result.value.model_dump(mode="json") | {"model": result.calls[-1].model}

    async def answer(self, key: str, label: str, schema: type[BaseModel], *, system: str, user: str, max_tokens: int,
                     **settings) -> dict[str, Any]:
        """The saved answer of this step, or a new one that is saved before anything else happens."""
        if key in self.saved:
            _say(key, self.saved[key], reused=True)
        else:
            with step(label):
                value = await self.ask(schema, system=system, user=user, max_tokens=max_tokens, **settings)
            _say(key, value)
            await self.keep({key: value})
        return self.saved[key]

    def thinking(self, tier: str) -> dict[str, Any]:
        """The settings of a call where the model should think before it answers."""
        return {"tier": tier, "thinking": "medium", "timeout": self.limits.writing_timeout_seconds}

    async def strong_answer(self, key: str, label: str, schema: type[BaseModel], *, system: str, user: str,
                            max_tokens: int) -> dict[str, Any]:
        """A step that wants the strong model and must not depend on it: see "Which model answered" above."""
        if key in self.saved:
            _say(key, self.saved[key], reused=True)
            return self.saved[key]
        failure = None
        with step(label):
            if self.limits.strong_try_seconds and not self.light_only:
                try:
                    value = await self.ask(schema, system=system, user=user, max_tokens=max_tokens, tier="strong", thinking="medium",
                                           patience="strong_step", attempts=1, timeout=self.limits.strong_try_seconds,
                                           retry_waits=list(gateway.BACKOFF_SECONDS["strong_step"]))     # shared with the repair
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
    """Run `work` for every item, a few at a time. Every item gets its turn even if the model fails for another; one that met a busy provider
    gets one more try alone. Then the last failure is raised. Anything else (a stopped job, a fault) starts no further item."""
    gate = asyncio.Semaphore(architect.DETAIL_CONCURRENCY)
    halted: list[Exception] = []

    async def one(item) -> None:
        async with RetrySlot(gate):             # a call that is only waiting to retry lets another one start
            if halted:
                raise halted[0]                 # nothing more is asked of the model: the answer could not be kept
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


def text_context(intake: Intake, profile: LearnerProfile, market: MarketSnapshot, outline: PlannedOutline, order: list[str]) -> str:
    """What every study-text request starts with: the learner (the same description the single-reply planner sends), the plan and its order."""
    context = architect._context(intake, profile, market)
    titles = {c.slug: c.title for c in outline.concepts}
    ordered = "\n".join(f"{n}. {titles[slug]}" for n, slug in enumerate(order, start=1))
    return f"{context}\n<outline>\n{outline.model_dump_json()}\n</outline>\n<study_order>\n{ordered}\n</study_order>"


async def text_batch(p: "_Planner", base: str, module: Module, slugs: list[str]) -> dict[str, dict[str, Any]]:
    """The study text of some concepts of one module, in one request: {slug: text, with the model that wrote it}. Concepts the model left out
    are simply not in the answer."""
    user = f"{base}\n<module>{module.slug}: {module.title}</module>\n<module_concepts>{json.dumps(slugs)}</module_concepts>"
    with step(f"the study text of {module.title}"):
        value = await p.ask(details_for(slugs), system=system_prompt("details"), user=user, max_tokens=architect.DETAILS_MAX_TOKENS,
                            tier=details_tier_for(p.provider), thinking="medium", timeout=300)
    _say(f"study text of {module.slug}", value)
    return {d["slug"]: d | {"model": value["model"]} for d in value["concepts"] if d["slug"] in slugs}


def writer(provider: str, api_key: str) -> "_Planner":
    """For writing study text on its own, after the plan: nothing is saved through it."""
    async def nothing(_patch: dict[str, Any], _numbers: dict[str, int]) -> None:
        return None

    return _Planner(provider, api_key, {}, nothing)


async def _study_text(p: _Planner, intake: Intake, profile: LearnerProfile, market: MarketSnapshot, outline: PlannedOutline,
                      order: list[str], priorities: dict[str, tuple[str, int]], checkpoint: Checkpoint) -> dict[str, ConceptDetail]:
    """Step 7: the study text, at most `details_batch` concepts per request. Returns {concept slug: text}."""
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
        testing_hooks.maybe_fail_module(outline.modules.index(module) + 1)      # no-op unless the test variable is set
        written = await text_batch(p, base, module, slugs)
        details.update({slug: ConceptDetail.model_validate(d) for slug, d in written.items()})
        p.counts = numbers()
        await p.keep({f"detail.{slug}": d for slug, d in written.items()})
        await keep_point()

    await _each(_details_batches(outline, details, limits.details_batch), text_of)
    return details


async def build_plan(
    intake: Intake, profile: LearnerProfile, market: MarketSnapshot, *, provider: str, api_key: str, saved: dict[str, Any], save: Save,
    embedder: Embedder, checkpoint: Checkpoint, notes: bool = True, light_only: bool = False,
) -> Plan:
    """Plan one subject. `saved` = the steps already in roadmaps.plan. Raises LLMError naming the step that could not be done."""
    p = _Planner(provider, api_key, saved, save, light_only=light_only)
    limits = p.limits
    minutes = get_limits().study_time.planned_minutes
    subject = ", ".join(intake.topics)
    intake_text = planner.intake_block(
        subject, goal=intake.goal, target_role=intake.target_role, start=[f"{level.domain}: {level.level}" for level in profile.levels],
        known=[*intake.known_topics, *profile.known_concepts])

    # 1. the standard parts of the subject and the areas that teach them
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
    if homeless:                                         # a standard part no area claimed goes to the closest one
        targets = [a for a in areas if a.kind == "subject"]
        vectors = await embedder.embed([headings[n] for n in homeless] + [f"{a.name}: {a.line}" for a in targets])
        planner.house_headings(areas, homeless, vectors[:len(homeless)], vectors[len(homeless):])
        log.info("planner: %d standard parts had no area and were given the closest one", len(homeless))
    home_of = {n: a.name for a in areas for n in a.covers}

    # 2. the topics of each area, then a second list of each subject area
    def covers(area: PlanArea) -> str:
        return "; ".join(headings[n] for n in area.covers)

    every = "\n".join(f"- {a.name}: {a.line}" + (f" Headings: {covers(a)}" if a.covers else "") for a in areas)
    p.counts = {"areas": len(areas), "areas_done": sum(f"topics.{a.id}" in p.saved for a in areas)}
    writing = p.thinking(planner_tier_for(provider))

    async def area_lists(wanted: list[PlanArea], step_key: str, label: str, request: Callable, counter: str) -> dict[str, list]:
        """One answer for every wanted area, a few at a time. `request` gives (schema, system prompt, user message) for an area.
        Returns {area id: its topics}."""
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
        """Nothing about the plan so far, and only the NAME of this area: its one-line description would be read as the whole list."""
        others = "\n".join(f"- {a.name}: {a.line}" for a in areas if a.id != area.id)
        user = f"{intake_text}\n<other_areas>\n{others}\n</other_areas>\n<area>\n{area.name}\n</area>"
        return CourseList, system_prompt("course_list"), user

    own = await area_lists(areas, "topics", "the topics of {}", topics_request, "areas_done")
    # the second list is written without seeing the first: whatever it names that the plan does not is added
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

    # 3. which later topics need a foundation topic of another area
    if any(t.level == "foundation" for t in planner.topics_of(areas)):
        value = await p.answer("links", "linking the areas", Needs, system=system_prompt("links"), user=planner.links_block(areas),
                               max_tokens=16000)
        planner.apply_links(areas, Needs.model_validate(value).topics)

    # 4. the final editor sees the whole plan; code applies its changes inside limits
    user = f"{intake_text}\n{plan_editor.headings_block(headings)}\n{plan_editor.plan_block(areas)}"
    value = await p.strong_answer("editor", "the final editor", Editor, system=system_prompt("editor"), user=user,
                                  max_tokens=EDITOR_MAX_TOKENS)
    changes = plan_editor.apply_editor(areas, Editor.model_validate(value), vector_of, limits, starter_limit=starter_limit)
    for text in changes.refused:
        log.info("planner editor, refused: %s", text)

    # 5. which topics of the subject matter most: picks from small groups, a few dozen groups per request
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

    # 6. size, and the graph the rest of the app knows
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
    writers = [value["model"] for key, value in answers.items() if key.startswith(("topics.", "second."))]
    deciders = [answers["areas"]["model"], answers["editor"]["model"]]
    added_by_editor = {a.name: [t.name for t in a.topics if t.from_editor] for a in areas}
    heading_report = plan_editor.coverage(headings, areas, changes.covered, home_of, added_by_editor, {t.id for t in left_out})
    for part in heading_report["missing"]:
        log.warning("planner: no topic is named for the standard part %d '%s' of the area %s", part["n"], part["heading"], part["area"])
    record = {
        "source": SOURCE,
        "areas_model": answers["areas"]["model"],
        "editor_model": answers["editor"]["model"],
        "topics_models": sorted(set(writers)),
        "models": {key: value["model"] for key, value in answers.items()},       # which model really answered every step
        "fallbacks": {key: value["fell_back"] for key, value in answers.items() if value.get("fell_back")},
        "basic": any(is_light(provider, model) for model in deciders) or
                 (planner_tier_for(provider) == "strong" and any(is_light(provider, model) for model in writers)),
        "usual_background": listed.usual_background,
        "headings": heading_report,
        "editor": changes.record(),
        "interview_ready_hours": limits.interview_ready_hours,
        "planned_minutes": planner.planned_minutes(fitted, minutes),
        "complete_minutes": planner.planned_minutes(areas, minutes),
        "complete_map": [a.model_dump(mode="json") for a in areas],
        "left_out": [t.id for t in left_out],
    }
    log.info("plan of %s: %d concepts (%d left out), %d equal names removed, %d added from the second list; editor: %d repeats and %d "
             "off-subject removed, %d added, %d refused; %d standard parts without a topic; fall-backs: %s",
             subject, len(outline.concepts), len(left_out), len(repeats), added, len(changes.repeats), len(changes.off_subject),
             len(changes.added), len(changes.refused), len(heading_report["missing"]), record["fallbacks"] or "none")
    return Plan(graph=graph, order=order, priorities=priorities, record=record, outline=outline)
