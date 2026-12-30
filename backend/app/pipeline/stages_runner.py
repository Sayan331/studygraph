"""
stages_runner.py - the background job of kind `build_stages`: the subjects of one roadmap, one after the other, each as a stage.

Why this file exists:
- A roadmap of several subjects takes many model calls. Each subject is planned by itself and saved as soon as it is done, so a failure, a daily
  limit, a "Stop" or a server restart loses nothing that was finished. "Continue" starts this job again, and it does only what is missing.
- Prepared stages are copied before the job starts and are usable at once. Here they only get their personal part.
- A planned stage is a PLAN (topics, links, order) with empty notes. The notes are written when the stage is first opened (notes_runner.py).

When it pauses (the stages not yet planned are marked, with the reason, and "Continue" goes on):
- the daily number of planned subjects is reached;
- the stronger model's daily limit is used up (the learner may go on with the light model);
- the key's daily limit is used up, the key is rejected, or the model's service fails twice in a row.
A single subject that cannot be planned is marked failed and the others are planned anyway.

Things a beginner may find surprising:
- Before every write the job reads its own row. If it is no longer running (stopped, or its roadmap deleted), it writes nothing more.
- A background job opens its own database sessions, and the learner's key is only a function argument, never stored or logged.
"""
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
    """The job is no longer running: stop without writing."""


class _Build:
    def __init__(self, job_id: UUID, roadmap_id: UUID, user_id: str, provider: str, api_key: str, light: bool, factory,
                 embedder: Embedder | None) -> None:
        self.job_id, self.roadmap_id, self.user_id = job_id, roadmap_id, user_id
        self.provider, self.api_key, self.light, self.factory, self._embedder = provider, api_key, light, factory, embedder
        self.counts: dict = {"stages_planned": 0}
        self.records: list[CallRecord] = []
        self.web: CountingLedger | None = None
        self.problems: list[tuple[str, str]] = []          # (error kind, message) of everything that did not finish
        self.strong_spent = False                          # the stronger model said its daily limit is used up

    @property
    def embedder(self) -> Embedder:
        self._embedder = self._embedder or get_embedder()
        return self._embedder

    # ---------- the job's row and safe writing ----------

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
            raise Stopped()                     # deleted
        return built

    # ---------- what every planned stage needs ----------

    async def shared_inputs(self, built: dict):
        """The learner profile and the market analysis, made once for the whole roadmap and reused by "Continue"."""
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

    # ---------- one stage ----------

    async def plan(self, built: dict, stage: dict, intake, profile, market) -> None:
        """Plan one subject and write its topics. Each finished part is saved at once, so a retry does not ask for it again."""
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
                basic = area_planner.is_light(self.provider, calls[-1].model)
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
        self.strong_spent = not self.light and strong_models <= quota_models

        shared = plan.get("shared")
        if shared is None:
            shared = await self.find_shared(stage, outline)
            await self.write(stages_repo.set_stage, self.roadmap_id, slug, patch={"shared": shared})
        ids = {item["topic"]: item["id"] for item in shared}
        kept, links = rules.without_shared(outline, ids)
        if not kept.concepts:                                   # the whole subject is already taught: keep it, better a repeat than nothing
            kept, links = outline, []
        keep = {c.slug for c in kept.concepts}
        known = personal_rules.known([(c.slug, c.title) for c in kept.concepts], intake.known_topics)

        async with self.factory() as session, session.begin():
            await self.guard(session)
            if not await stages_repo.has_content(session, self.roadmap_id, slug):
                await stages_repo.write_stage(session, self.roadmap_id, slug, kept, [s for s in order if s in keep], priorities, links)
                if known:
                    topics = await subjects_repo.topics(session, self.roadmap_id, slug)
                    for topic in topics:
                        said = known.get(topic["slug"])
                        if said:
                            await subjects_repo.add_note(session, topic["id"], {"kind": "known", "reason_from": "known", "quote": said})
            await stages_repo.set_stage(session, self.roadmap_id, slug, state="ready", patch={"error": "", "pause": ""})
            await self.reorder(session)
            await stages_repo.set_status(session, self.roadmap_id)

    async def find_shared(self, stage: dict, outline) -> list[dict]:
        """Topics of this subject that a finished stage already teaches: the titles must be very close AND the light model must say "same"."""
        earlier = await self.read(stages_repo.existing_topics, self.roadmap_id, stage["slug"])
        if not earlier:
            return []
        new = [(c.slug, c.title) for c in outline.concepts]
        vectors = await self.embedder.embed([t for _, t in new] + [t["title"] for t in earlier])
        pairs = rules.close_pairs(new, [(t["id"], t["title"]) for t in earlier], vectors[:len(new)], vectors[len(new):],
                                  get_limits().cores.overlap_similarity)
        if not pairs:
            return []
        title_of, by_id = dict(new), {t["id"]: t for t in earlier}
        stage_titles = {s["slug"]: s["title"] for s in (await self.load())["stages"]}
        asked = [(title_of[slug], by_id[i]["title"], stage_titles.get(by_id[i]["stage"], "")) for slug, i in pairs]
        try:
            answer = await agent.same_topics(agent.Model(provider=self.provider, api_key=self.api_key, patience="background"), asked)
        except LLMError as err:
            if err.kind == "auth":
                raise
            log.warning("job %s: shared topics not checked (%s), both stages keep them", self.job_id, err.kind)
            return []
        same = {p.n for p in answer.pairs if p.same}
        return [{"topic": slug, "id": i, "title": title_of[slug], "with_title": by_id[i]["title"], "stage": by_id[i]["stage"]}
                for n, (slug, i) in enumerate(pairs, 1) if n in same]

    async def reorder(self, session) -> None:
        """Stages in the order the learner saw them, except where one needs a topic another one teaches."""
        built = await subjects_repo.load_built(session, self.roadmap_id, self.user_id)
        listed = sorted(built["stages"], key=lambda s: s["plan"].get("listed", 0))
        needs = await stages_repo.stage_needs(session, self.roadmap_id)
        await stages_repo.reorder(session, self.roadmap_id, rules.order_stages([s["slug"] for s in listed], needs))

    async def personal(self, built: dict, stage: dict) -> None:
        """The personal part of one stage. A failure is noted on the stage and does not stop the build."""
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
        except Exception as err:            # only the kind or type: a database error can hold what the learner typed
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

    # ---------- the whole job ----------

    async def pause(self, stages: list[dict], why: str) -> None:
        for stage in stages:
            await self.write(stages_repo.set_stage, self.roadmap_id, stage["slug"], state="paused",
                             patch={"pause": why, "error": PAUSES[why]})
        self.problems.append(("auth" if why == "auth" else "paused", PAUSES[why]))

    async def run(self) -> None:
        built = await self.load()
        total = len(built["stages"])
        await self.show("starting", stages=total)
        for stage in [s for s in built["stages"] if s["state"] == "ready"]:         # prepared ones first: they are usable already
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
        """Write the job's last state. A job that was stopped is left as the stop left it."""
        built = await self.read(subjects_repo.load_built, self.roadmap_id, self.user_id)
        async with self.factory() as session, session.begin():
            if built:
                unfinished = [s for s in built["stages"] if s["state"] != "ready"
                              or s["plan"].get("personal", {}).get("state") in ("pending", "failed")]
                if not unfinished and "texts" in built["analysis"]:
                    # the form's texts were kept only for the personal parts: drop them, so only the subjects and their short quotes stay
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
    """Never raises: every outcome ends in the job row and in the stages' states."""
    build = _Build(job_id, roadmap_id, user_id, provider, api_key, light, session_factory or runner._default_factory(), embedder)
    recorder_token = gateway.call_recorder.set(build.records)
    label_token = gateway.call_label.set(str(job_id)[:8])
    try:
        await build.write(repo.update_job, job_id, status="running", stage="starting", only_active=True)
        await build.run()
        await build.finish()
    except Stopped:
        log.info("job %s: stopped, nothing more is written", job_id)
    except Exception as err:          # only the type: a database error message can hold what the learner typed
        log.error("job %s: unexpected error (%s)", job_id, type(err).__name__)
        try:
            await build.finish("failed", repo.format_error("internal", f"Something went wrong ({type(err).__name__}). What was finished is kept."))
        except Exception as again:
            log.error("job %s: could not record the failure (%s)", job_id, type(again).__name__)
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
