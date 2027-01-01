"""Plan and build stages for a multi-subject roadmap."""
import asyncio
import logging
from uuid import UUID

from app.agents import architect, area_planner, market_analyst, profiler, subjects as agent
from app.algorithms import personal as personal_rules, stages as rules
from app.db import quota_repo, repo, stages_repo, subjects_repo
from app.ingestion.embedder import Embedder
from app.ingestion.ledger import CountingLedger, DbLedger
from app.limits import get_limits
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError, resolve_model
from app.pipeline import runner
from app.pipeline.personal_runner import fit_stage
from app.pipeline.resolve_runner import get_embedder
from app.schemas.graph import ConceptOutline
from app.schemas.planner import PlannedOutline
from app.schemas.profile import Intake
from app.settings import NEW_PLANNER_DEADLINE_SECONDS, get_settings

log = logging.getLogger("studygraph.subjects")

PROVIDER_FAILURES = {"unavailable", "rate_limit", "connection", "timeout", "other"}
PAUSES = {
    "daily": "You have reached today's limit of planned subjects. Press Continue tomorrow.",
    "strong": "The stronger model's daily limit is used up. Press Continue tomorrow, or go on now with the light model: those stages are marked basic.",
    "quota": "Your model key's daily limit is used up. Press Continue tomorrow.",
    "provider": "The model's service kept failing. Press Continue in a while.",
    "auth": "Your model key was rejected. Check it in Settings, then press Continue.",
}
ONE_PERSONAL_MINUTES = 7


class Stopped(Exception):
    """Raised when a build job is stopped."""


class _Build:
    def __init__(self, job_id: UUID, roadmap_id: UUID, user_id: str, provider: str, api_key: str, light: bool, factory,
                 embedder: Embedder | None) -> None:
        self.job_id, self.roadmap_id, self.user_id = job_id, roadmap_id, user_id
        self.provider, self.api_key, self.light, self.factory, self._embedder = provider, api_key, light, factory, embedder
        self.counts: dict = {"stages_planned": 0}
        self.records: list[CallRecord] = []
        self.web: CountingLedger | None = None
        self.problems: list[tuple[str, str]] = []
        self.strong_spent = False

    @property
    def embedder(self) -> Embedder:
        self._embedder = self._embedder or get_embedder()
        return self._embedder


    async def guard(self, session) -> None:
        if not await stages_repo.job_active(session, self.job_id):
            raise Stopped()

    async def write(self, fn, *args, **kwargs):
        async with self.factory() as session, session.begin():
            await self.guard(session)
            return await fn(session, *args, **kwargs)

    async def read(self, fn, *args, **kwargs):
        async with self.factory() as session:
            return await fn(session, *args, **kwargs)

    def numbers(self) -> dict:
        web = {"web_credits_used": self.web.net("web_searches")} if self.web else {}
        return self.counts | web

    async def show(self, stage: str, **counts) -> None:
        self.counts |= counts
        log.info("job %s stage: %s", self.job_id, stage)
        await self.write(repo.update_job, self.job_id, stage=stage, counts=self.numbers(), only_active=True)

    def cleaned(self, message: str) -> str:
        return message.replace(self.api_key, "[key]")[:600]

    async def load(self) -> dict:
        built = await self.read(subjects_repo.load_built, self.roadmap_id, self.user_id)
        if built is None:
            raise Stopped()
        return built


    async def shared_inputs(self, built: dict):
        intake = Intake.model_validate(built["intake"])
        saved = await self.read(repo.load_resume_state, self.roadmap_id, self.user_id)
        profile = saved.profile if saved else None
        planner = built["plan"].get("planner")
        of_areas = planner == area_planner.NAME
        if profile is None:
            await self.show("profiler")
            answers = {a.question: a.answer for a in intake.answers if a.answer.strip()}
            found = await profiler.build_profile(intake, answers, provider=self.provider, api_key=self.api_key, patience="background",
                                                 **({"planner": True, "attempts": get_limits().planner.step_attempts} if of_areas else {}))
            profile = found.value
            await self.write(repo.save_learner_profile, self.roadmap_id, self.user_id, profile)

        domain = ", ".join(intake.topics)
        market = await self.read(repo.load_latest_market_snapshot, domain) if built["plan"].get("market_done") else None
        if market is None:
            await self.show("market_analyst")
            web_left = await runner._web_credits_left(self.factory, self.user_id)
            search = None
            if web_left > 0:
                self.web = CountingLedger(DbLedger(self.factory), caps={"web_searches": web_left})
                search = runner.market_search(self.factory, self.web)
            else:
                market = await self.read(repo.load_latest_market_snapshot, domain)
            if market is None:
                analysed = await market_analyst.analyse(domain, intake.target_role, provider=self.provider, api_key=self.api_key,
                                                        search=search, patience="background")
                market = analysed.value
                await self.write(repo.save_market_snapshot, market)
            await self.write(repo.merge_plan, self.roadmap_id, {"market_done": True})
        return intake, profile, market


    async def plan(self, built: dict, stage: dict, intake, profile, market) -> None:
        slug, plan = stage["slug"], stage["plan"]
        planner = built["plan"].get("planner")
        others = [s["title"] for s in built["stages"] if s["slug"] != slug]
        one = rules.stage_intake(intake, plan["subject"], stage["level"])
        mine = rules.stage_profile(profile, plan["subject"], others)
        first_record = len(self.records)

        if "outline" not in plan:
            if planner == area_planner.NAME:
                async def save(steps: dict, numbers: dict[str, int]) -> None:
                    await self.write(stages_repo.add_saved_steps, self.roadmap_id, slug, steps)
                    await self.show(f"planning {stage['title']}", **numbers)

                async def nothing(*_args) -> None:
                    return None

                done = await area_planner.build_plan(one, mine, market, provider=self.provider, api_key=self.api_key,
                                                     saved=plan.get("saved", {}), save=save, embedder=self.embedder, checkpoint=nothing,
                                                     notes=False, light_only=self.light)
                outline, order, priorities = done.outline, done.order, done.priorities
                basic = done.record["basic"]
            else:
                outline, calls = await architect.build_outline(one, mine, market, provider=self.provider, api_key=self.api_key,
                                                               tier="cheap" if self.light else "strong")
                order = architect.study_order(outline)
                ranked = rules.topic_priorities(order, {c.slug: c.market_weight for c in outline.concepts},
                                                get_limits().planner.must_know_share)
                priorities = {s: (p, None) for s, p in ranked.items()}
                basic = area_planner.is_basic(self.provider, calls[-1].model)
            found = {"outline": outline.model_dump(mode="json"), "order": order, "priorities": priorities}
            await self.write(stages_repo.set_stage, self.roadmap_id, slug, patch=found, basic=basic)
            plan = plan | found
        else:
            outline = (PlannedOutline if planner == area_planner.NAME else ConceptOutline).model_validate(plan["outline"])
            order = plan["order"]
        priorities = {k: tuple(v) for k, v in plan["priorities"].items()}
        strong_models = {resolve_model(self.provider, "strong")}
        if strong_models == {gateway.GEMINI_HELIUM}:
            strong_models.add(gateway.GEMINI_HELIUM_BACKUP)
        quota_models = {r.model for r in self.records[first_record:] if r.error_kind == "quota_exhausted"}
        self.strong_spent = not self.light and not gateway.same_model(self.provider) and strong_models <= quota_models

        shared = plan.get("shared")
        overlaps = plan.get("overlaps", [])
        if shared is None:
            shared, overlaps = await self.find_shared(stage, outline)
            await self.write(stages_repo.set_stage, self.roadmap_id, slug, patch={"shared": shared, "overlaps": overlaps})
        ids = {item["topic"]: item["id"] for item in shared}
        kept, links = rules.without_shared(outline, ids)
        if not kept.concepts:
            kept, links = outline, []
        keep = {c.slug for c in kept.concepts}
        known = personal_rules.known([(c.slug, c.title) for c in kept.concepts], intake.known_topics)
        overlapping = {item["topic"]: item for item in overlaps}
        titles = {s["slug"]: s["title"] for s in built["stages"]}

        async with self.factory() as session, session.begin():
            await self.guard(session)
            if not await stages_repo.has_content(session, self.roadmap_id, slug):
                await stages_repo.write_stage(session, self.roadmap_id, slug, kept, [s for s in order if s in keep], priorities, links)
                if known or overlapping:
                    topics = await subjects_repo.topics(session, self.roadmap_id, slug)
                    for topic in topics:
                        said = known.get(topic["slug"])
                        if said:
                            await subjects_repo.add_note(session, topic["id"], {"kind": "known", "reason_from": "known", "quote": said})
                        overlap = overlapping.get(topic["slug"])
                        if overlap:
                            await subjects_repo.add_note(session, topic["id"], {
                                "kind": "overlap", "reason_from": "overlap", "quote": overlap["with_title"],
                                "project": titles.get(overlap["stage"], "")})
            await stages_repo.set_stage(session, self.roadmap_id, slug, state="ready", patch={"error": "", "pause": ""})
            await self.reorder(session)
            await stages_repo.set_status(session, self.roadmap_id)

    async def find_shared(self, stage: dict, outline) -> tuple[list[dict], list[dict]]:
        earlier = await self.read(stages_repo.existing_topics, self.roadmap_id, stage["slug"])
        if not earlier:
            return [], []
        new = [(c.slug, c.title) for c in outline.concepts]
        vectors = await self.embedder.embed([t for _, t in new] + [t["title"] for t in earlier])
        limits = get_limits().cores
        candidates = rules.overlap_candidates(new, [(t["id"], t["title"]) for t in earlier], vectors[:len(new)], vectors[len(new):],
                                              limits.overlap_similarity, limits.overlap_candidates)
        if not candidates:
            return [], []
        stages = (await self.load())["stages"]
        stage_titles = {s["slug"]: s["title"] for s in stages}
        summaries = {}
        for s in stages:
            if "core" not in s["plan"]:
                for c in s["plan"].get("outline", {}).get("concepts", []):
                    summaries[f"{s['slug']}.{c['slug']}"] = c.get("summary")
        by_id = {t["id"]: t for t in earlier}
        topics = {c.slug: c for c in outline.concepts}

        def earlier_topic(topic: dict) -> dict:
            teaches = summaries.get(topic["slug"]) or rules.short_description(topic["description"] or "")
            return {"title": topic["title"], "teaches": teaches, "subject": stage_titles.get(topic["stage"], "")}

        asked = [{"title": topics[slug].title, "teaches": topics[slug].summary,
                  "candidates": [earlier_topic(by_id[i]) for i in ids]} for slug, ids in candidates.items()]
        model = agent.Model(provider=self.provider, api_key=self.api_key, patience="background")
        try:
            answer = await agent.same_topics(model, asked)
        except LLMError as err:
            if err.kind == "auth":
                raise
            log.warning("job %s: shared topics not checked (%s), both stages keep them", self.job_id, err.kind)
            return [], []
        choices = {}
        for item in answer.pairs:
            choices.setdefault(item.n, set()).add(item.same)
        chosen, pairs = [], []
        for n, (slug, ids) in enumerate(candidates.items(), 1):
            answers = choices.get(n, set())
            if len(answers) != 1:
                continue
            number = answers.pop()
            if 1 <= number <= len(ids):
                topic = by_id[ids[number - 1]]
                chosen.append({"topic": slug, "id": topic["id"], "title": topics[slug].title,
                               "with_title": topic["title"], "stage": topic["stage"]})
                pair = asked[n - 1]
                pairs.append(pair | {"candidates": [pair["candidates"][number - 1]]})
        if not chosen:
            return [], []

        try:
            checked = await agent.missing_ideas(model, pairs)
        except LLMError as err:
            if err.kind == "auth":
                raise
            log.warning("job %s: missing ideas not checked (%s), keeping all topics", self.job_id, err.kind)
            return [], chosen

        replies = {}
        for item in checked.items:
            replies.setdefault(item.n, []).append(item)
        shared, overlaps = [], []
        for n, (topic, pair) in enumerate(zip(chosen, pairs, strict=True), 1):
            items = replies.get(n, [])
            if (len(items) == 1 and items[0].closest == 1 and not items[0].missing
                    and pair["candidates"][0]["teaches"].strip()):
                shared.append(topic)
            else:
                overlaps.append(topic)
        # Keep a stage intact if every topic would be removed.
        if len(shared) == len(topics):
            return [], chosen
        return shared, overlaps

    async def reorder(self, session) -> None:
        built = await subjects_repo.load_built(session, self.roadmap_id, self.user_id)
        listed = sorted(built["stages"], key=lambda s: s["plan"].get("listed", 0))
        needs = await stages_repo.stage_needs(session, self.roadmap_id)
        await stages_repo.reorder(session, self.roadmap_id, rules.order_stages([s["slug"] for s in listed], needs))

    async def personal(self, built: dict, stage: dict) -> None:
        if stage["plan"].get("personal", {}).get("state") not in ("pending", "failed"):
            return
        await self.show(f"fitting {stage['title']}")
        model = agent.Model(provider=self.provider, api_key=self.api_key, patience="background")
        try:
            async with asyncio.timeout(ONE_PERSONAL_MINUTES * 60):
                found = await fit_stage(factory=self.factory, roadmap_id=self.roadmap_id, user_id=self.user_id, stage=stage["slug"],
                                        title=stage["title"], sources=rules.to_sources(built["analysis"].get("texts", [])), model=model,
                                        embedder=self.embedder, notes_now="core" in stage["plan"], guard=self.guard)
        except Stopped:
            raise
        except Exception as err:            # Expose only the error type; database messages may contain learner text.
            if isinstance(err, LLMError):
                kind, message = err.kind, self.cleaned(str(err))
            else:
                kind, message = "internal", f"Something went wrong ({type(err).__name__})."
            log.warning("job %s: personal part of a stage failed (%s)", self.job_id, kind)
            await self.write(subjects_repo.set_personal, self.roadmap_id, stage["slug"], {"state": "failed", "error": message})
            self.problems.append((kind, message))
            return
        for key, value in found.items():
            self.counts[key] = self.counts.get(key, 0) + value


    async def pause(self, stages: list[dict], why: str) -> None:
        for stage in stages:
            await self.write(stages_repo.set_stage, self.roadmap_id, stage["slug"], state="paused",
                             patch={"pause": why, "error": PAUSES[why]})
        self.problems.append(("auth" if why == "auth" else "paused", PAUSES[why]))

    async def run(self) -> None:
        built = await self.load()
        total = len(built["stages"])
        await self.show("starting", stages=total)
        for stage in [s for s in built["stages"] if s["state"] == "ready"]:
            await self.personal(built, stage)

        todo = [s["slug"] for s in built["stages"] if s["state"] != "ready"]
        if not todo:
            return
        built = await self.load()
        left = [s for s in built["stages"] if s["slug"] in todo]
        try:
            intake, profile, market = await self.shared_inputs(built)
        except LLMError as err:
            why = {"auth": "auth", "quota_exhausted": "quota"}.get(err.kind, "provider")
            await self.pause(left, why)
            return

        planned_before = await self.read(stages_repo.stages_planned_today, self.user_id) - self.counts["stages_planned"]
        deadline = (NEW_PLANNER_DEADLINE_SECONDS if built["plan"].get("planner") == area_planner.NAME
                    else get_settings().planning_deadline_seconds)
        streak = 0
        for number, slug in enumerate(todo):
            built = await self.load()
            remaining = [s for s in built["stages"] if s["slug"] in todo[number:]]
            stage = next((s for s in remaining if s["slug"] == slug), None)
            if stage is None:
                continue
            if planned_before + self.counts["stages_planned"] >= get_limits().subjects.stages_per_day:
                await self.pause(remaining, "daily")
                return
            if self.strong_spent:
                await self.pause(remaining, "strong")
                return
            if streak >= 2:
                await self.pause(remaining, "provider")
                return
            await self.write(stages_repo.set_stage, self.roadmap_id, slug, state="planning", patch={"error": "", "pause": ""})
            await self.show(f"planning {stage['title']}", stage_number=total - len(todo) + number + 1)
            try:
                async with asyncio.timeout(deadline) as limit:
                    await self.plan(built, stage, intake, profile, market)
            except Stopped:
                raise
            except LLMError as err:
                if err.kind in ("auth", "quota_exhausted"):
                    await self.pause(remaining, "auth" if err.kind == "auth" else "quota")
                    return
                streak = streak + 1 if err.kind in PROVIDER_FAILURES else 0
                await self.failed(stage, err.kind, self.cleaned(str(err)))
                continue
            except TimeoutError:
                if limit.expired():
                    await self.failed(stage, "deadline", f"Planning took longer than {deadline / 60:.0f} minutes and was stopped.")
                else:
                    await self.failed(stage, "internal", "Something went wrong (TimeoutError).")
                continue
            except Exception as err:
                log.error("job %s: planning a stage failed (%s)", self.job_id, type(err).__name__)
                await self.failed(stage, "internal", f"Something went wrong ({type(err).__name__}).")
                continue
            streak = 0
            await self.show(f"planned {stage['title']}", stages_planned=self.counts["stages_planned"] + 1)
            built = await self.load()
            await self.personal(built, next(s for s in built["stages"] if s["slug"] == slug))

    async def failed(self, stage: dict, kind: str, message: str) -> None:
        log.warning("job %s: a stage failed (%s)", self.job_id, kind)
        await self.write(stages_repo.set_stage, self.roadmap_id, stage["slug"], state="failed", patch={"error": message})
        self.problems.append((kind, message))

    async def finish(self, status: str | None = None, error: str | None = None) -> None:
        built = await self.read(subjects_repo.load_built, self.roadmap_id, self.user_id)
        async with self.factory() as session, session.begin():
            if built:
                unfinished = [s for s in built["stages"] if s["state"] != "ready"
                              or s["plan"].get("personal", {}).get("state") in ("pending", "failed")]
                if not unfinished and "texts" in built["analysis"]:
                    # Keep form text only for the personal stage.
                    await subjects_repo.save_analysis(session, self.roadmap_id,
                                                      {k: v for k, v in built["analysis"].items() if k != "texts"})
                self.counts["stages_ready"] = sum(s["state"] == "ready" for s in built["stages"])
            if status is None:
                if not self.problems:
                    status, error = "done", None
                else:
                    kind, message = next((p for p in self.problems if p[0] in ("auth", "paused")), self.problems[0])
                    waiting = sum(s["state"] != "ready" for s in built["stages"]) if built else 0
                    if kind not in ("auth", "paused") and waiting:
                        message = f"{waiting} of {len(built['stages'])} subjects are not planned yet. {message}"
                    status, error = "needs_key" if kind == "auth" else "failed", repo.format_error(kind, message)
            counts = runner.tally(self.records, self.provider) | self.numbers()
            await repo.update_job(session, self.job_id, status=status, stage="done", counts=counts, error=error, only_active=True)
            if built:
                await stages_repo.set_status(session, self.roadmap_id)


async def run_build_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, provider: str, api_key: str, light: bool = False,
    session_factory=None, embedder: Embedder | None = None,
) -> None:
    build = _Build(job_id, roadmap_id, user_id, provider, api_key, light, session_factory or runner._default_factory(), embedder)
    recorder_token = gateway.call_recorder.set(build.records)
    label_token = gateway.call_label.set(str(job_id)[:8])
    try:
        await build.write(repo.update_job, job_id, status="running", stage="starting", only_active=True)
        await build.run()
        await build.finish()
    except Stopped:
        log.info("job %s: stopped, nothing more is written", job_id)
    except Exception as err:          # Expose only the error type; database messages may contain learner text.
        log.error("job %s: unexpected error (%s)", job_id, type(err).__name__)
        try:
            await build.finish("failed", repo.format_error("internal", f"Something went wrong ({type(err).__name__}). What was finished is kept."))
        except Exception as again:
            log.error("job %s: could not record the failure (%s)", job_id, type(again).__name__)
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
