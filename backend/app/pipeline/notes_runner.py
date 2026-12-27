"""
notes_runner.py - the background job of kind `write_notes`: the notes of one planned stage, written when it is first opened.

Why this file exists:
- A stage is planned with its topics, links and order but no notes, so a big roadmap is usable long before every word of it is written, and a
  stage nobody opens costs nothing.
- The notes are written with the same prompts the planner uses (each planner its own), module by module, and saved after every request. A
  failure or a stop keeps what was written; asking again writes only what is missing.

Things a beginner may find surprising:
- The request includes the whole stage's plan, so the model writes each topic knowing what comes before and after it.
- Before every write the job reads its own row: a stopped or deleted job writes nothing.
"""
import asyncio
import logging
from uuid import UUID

from app.agents import architect, area_planner
from app.algorithms import stages as rules
from app.db import repo, stages_repo, subjects_repo
from app.limits import get_limits
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError
from app.pipeline import runner
from app.schemas.graph import ConceptDetail, ConceptOutline, MarketSnapshot, Module, OutlineConcept
from app.schemas.planner import PlannedOutline
from app.schemas.profile import Intake, LearnerProfile

log = logging.getLogger("studygraph.subjects")

DEADLINE_SECONDS = 30 * 60
STOP_AT_ONCE = {"auth", "quota_exhausted"}       # asking for the next module would fail the same way


class Stopped(Exception):
    pass


def outline_of(plan: dict, planner: str, concepts: list[dict]):
    """The stage's plan as an outline, with the topics added for the learner (they are not in the planner's outline) in their own module."""
    model = PlannedOutline if planner == area_planner.NAME else ConceptOutline
    outline = model.model_validate(plan["outline"])
    present = {c["slug"] for c in concepts}
    kept = [c for c in outline.concepts if c.slug in present]                          # topics an earlier stage teaches are not here
    known = {c.slug for c in outline.concepts}
    extras = [c for c in concepts if c["slug"] not in known]
    modules = [m for m in outline.modules if any(c.module == m.slug for c in kept)]
    modules += [Module(slug=m, title=next(c["module_title"] for c in extras if c["module"] == m)) for m in dict.fromkeys(c["module"] for c in extras)]
    added = [OutlineConcept(slug=c["slug"], title=c["title"], module=c["module"], level=c["level"], summary=c["quote"][:300] or c["title"],
                            est_minutes=c["est_minutes"], market_weight=1.0) for c in extras]
    slugs = {c.slug for c in kept}
    edges = [e for e in outline.edges if e.source in slugs and e.target in slugs]
    # model_copy: the planner's outline was checked when it was made; topics taken out or added must not fail its size rules
    return outline.model_copy(update={"modules": modules, "concepts": kept + added, "edges": edges})


async def run_notes_job(
    *, job_id: UUID, roadmap_id: UUID, user_id: str, stage: str, provider: str, api_key: str, session_factory=None,
    deadline_seconds: float = DEADLINE_SECONDS,
) -> None:
    """Never raises: every outcome ends in the job row."""
    factory = session_factory or runner._default_factory()
    records: list[CallRecord] = []
    recorder_token = gateway.call_recorder.set(records)
    label_token = gateway.call_label.set(str(job_id)[:8])
    counts: dict = {"stage_slug": stage, "written": 0}

    async def guard(session) -> None:
        if not await stages_repo.job_active(session, job_id):
            raise Stopped()

    async def update(**fields) -> None:
        async with factory() as session, session.begin():
            await repo.update_job(session, job_id, counts=counts | runner.tally(records, provider), only_active=True, **fields)

    async def work() -> None:
        async with factory() as session:
            built = await subjects_repo.load_built(session, roadmap_id, user_id)
            row = next((s for s in built["stages"] if s["slug"] == stage), None) if built else None
            if row is None or "outline" not in row["plan"]:
                return                                  # deleted, or a prepared stage: it has its notes
            concepts = await stages_repo.stage_concepts(session, roadmap_id, stage)
            saved = await repo.load_resume_state(session, roadmap_id, user_id)
            intake = Intake.model_validate(built["intake"])
            market = await repo.load_latest_market_snapshot(session, ", ".join(intake.topics))
        missing = [c for c in concepts if not c["written"]]
        counts.update(total=len(concepts), written=len(concepts) - len(missing))
        if not missing:
            return
        planner = built["plan"].get("planner")
        outline = outline_of(row["plan"], planner, concepts)
        subject = row["plan"].get("subject", row["title"])
        others = [s["title"] for s in built["stages"] if s["slug"] != stage]
        one = rules.stage_intake(intake, subject, row["level"])
        profile = saved.profile if saved else None
        profile = rules.stage_profile(profile, subject, others) if profile else LearnerProfile.model_construct(
            levels=[], known_concepts=[], target_depth="core", deadline_days=None, feasibility="comfortable", feasibility_note="",
            assumptions=[], weekly_minutes=None, total_hours=None)
        market = market or MarketSnapshot.model_construct(domain=subject, skills=[], sources=[])

        order = [s for s in row["plan"]["order"] if any(c.slug == s for c in outline.concepts)]
        order += [c.slug for c in outline.concepts if c.slug not in order]
        await update(status="running", stage="writing")
        wanted = {c["slug"] for c in missing}
        of_areas = planner == area_planner.NAME
        size = get_limits().planner.details_batch if of_areas else len(wanted)
        base = area_planner.text_context(one, profile, market, outline, order) if of_areas else None
        writer = area_planner.writer(provider, api_key) if of_areas else None
        failure: LLMError | None = None
        for module in outline.modules:
            slugs = [c.slug for c in outline.concepts if c.module == module.slug and c.slug in wanted]
            for start in range(0, len(slugs), size):
                batch = slugs[start:start + size]
                async with factory() as session:
                    await guard(session)
                try:
                    if of_areas:
                        found = await area_planner.text_batch(writer, base, module, batch)
                        details = {s: ConceptDetail.model_validate(d) for s, d in found.items()}
                    else:
                        details = await architect.write_module(module, outline, batch, one, profile, market, provider=provider,
                                                               api_key=api_key)
                except LLMError as err:
                    if err.kind in STOP_AT_ONCE:
                        raise
                    failure = err
                    log.warning("notes job %s: one module failed (%s)", job_id, err.kind)
                    continue
                async with factory() as session, session.begin():
                    await guard(session)
                    counts["written"] += await stages_repo.write_content(session, roadmap_id, stage, details)
                await update(stage=f"writing {module.title}")
        if counts["written"] < counts["total"]:
            raise failure or LLMError("Some topics have no notes yet.", "bad_output")

    try:
        try:
            async with factory() as session, session.begin():
                await repo.update_job(session, job_id, status="running", stage="starting", only_active=True)
            async with asyncio.timeout(deadline_seconds):
                await work()
            await update(status="done", stage="done", error=None)
        except Stopped:
            log.info("notes job %s: stopped, nothing more is written", job_id)
        except LLMError as err:
            message = f"{counts['written']} of {counts.get('total', 0)} topics have notes. {str(err).replace(api_key, '[key]')}"
            await update(status="needs_key" if err.kind == "auth" else "failed", error=repo.format_error(err.kind, message[:600]))
        except TimeoutError:
            await update(status="failed", error=repo.format_error("deadline", "Writing took too long. What was written is kept: try again."))
    except Exception as err:          # only the type: a database error message can hold what the learner typed
        log.error("notes job %s: unexpected error (%s)", job_id, type(err).__name__)
        try:
            await update(status="failed", error=repo.format_error("internal", f"Something went wrong ({type(err).__name__})."))
        except Exception as again:
            log.error("notes job %s: could not record the failure (%s)", job_id, type(again).__name__)
    finally:
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
