"""
subjects.py - the subject form of "New roadmap": find the subjects a learner needs, let them choose, build one. Routes under /subjects.

Why this file exists:
- "Find" stores nothing: it cleans the form, asks the model (only if there is free text to read, and once more if that gave nothing) and keeps a
  suggestion only when code finds its words in the form, or (for "usual for" a role) the role's name. A prepared subject named in the text is
  added by code.
- "Build" makes ONE roadmap with one stage per chosen subject. A subject with a prepared core is copied at once; the others are planned one
  after the other by a background job (pipeline/stages_runner.py), which pauses at daily limits and can be stopped and continued.
- The notes of a planned stage are written when it is first opened (pipeline/notes_runner.py).
- Every route answers 503 while the server setting SUBJECTS_ENABLED is off (the default), and before the database has the tables (migration 014).
"""
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import quota
from app.agents import subjects as agent
from app.algorithms import personal, stages as stage_rules, subjects as rules
from app.api.access import NOT_FOUND, require_writable
from app.api.deps import current_user_id, invited_user_id
from app.api.throttle import rate_limit
from app.db import core_repo, erase_repo, project_repo, repo, stages_repo, subjects_repo
from app.db.session import get_session
from app.ingestion.embedder import Embedder
from app.limits import get_limits
from app.llm.gateway import LLMError, load_models
from app.agents import area_planner
from app.pipeline.notes_runner import run_notes_job
from app.pipeline.resolve_runner import get_embedder
from app.pipeline.stages_runner import run_build_job
from app.schemas.subjects import (BuildJob, BuildSubjects, ChosenSubject, ContinueBuild, CoreChoice, CoreOption, FindSubjects, FoundSubjects,
                                  LeftOut, MatchedSubject, MatchSubject, PersonalState, Plan, PlanAnswer, PlanForm, PlanSubject, Prepared,
                                  SharedTopic, SubjectBuilt, Suggestion, TopicNote)
from app.settings import get_settings

NOT_READY = "The subject form is not switched on yet on this server."
EMPTY = "Tell us something first: your goal in your own words, a role, a job description, or a subject you want."
NO_KEY = "Add your model key in Settings first."
BAD_NAME = "That does not look like a subject's name. Use a few words, such as Operating Systems."
NO_PROJECTS = "Projects are not switched on on this server."
DATE_PASSED = "The date you chose has passed. Pick a later one, or leave it empty."
NOT_TICKED = "Tick the subjects you want."
NOT_OFFERED = "That prepared subject was not offered for this one."
NOTHING_TO_CONTINUE = "There is nothing left to build in this roadmap."
NO_STAGE = "This roadmap has no such subject."
NOT_PLANNED_YET = "This subject is not planned yet."
BUSY = "Another job for this roadmap is still running."
CHAT_WRITES = "Your own chat writes the notes of this subject. Open the prompt pack."
MOST_SUBJECTS_STORED = 20
BUILD_RUNNING = ("queued", "running")


def switched_on() -> None:
    """The server's switch. On the router, so it also covers a route added later, before anything else is looked at."""
    if not get_settings().subjects_enabled:
        raise HTTPException(status_code=503, detail=NOT_READY)


router = APIRouter(prefix="/subjects", tags=["subjects"], dependencies=[Depends(switched_on)])


def embedder() -> Embedder:
    return get_embedder()


async def ready(session: AsyncSession = Depends(get_session)) -> AsyncSession:
    if not await erase_repo.is_ready(session):
        raise HTTPException(status_code=503, detail=NOT_READY)
    return session


def _provider(name: str) -> str:
    provider = name.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    return provider


async def _projects(session: AsyncSession, ids: list[UUID], user_id: str) -> list[rules.Project]:
    """What may be quoted from the learner's own projects: what was found in them and what they wrote about their part."""
    if not ids:
        return []
    if not get_settings().projects_enabled:
        raise HTTPException(status_code=400, detail=NO_PROJECTS)
    out = []
    for project_id in ids:
        project = await project_repo.load(session, project_id, user_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        lines = [f"{f.kind}: {f.name}. {f.quote}" for f in project["findings"].findings]
        lines += [project["my_part"], *project["answers"].values()]
        text, _ = rules.remove_orders("\n".join(line for line in lines if line.strip()))
        out.append(rules.Project(project["name"], text))
    return out


async def _read_form(session: AsyncSession, form: PlanForm, user_id: str) -> tuple[PlanForm, list[rules.Source], bool, int]:
    """(the cleaned form, the texts a reason may quote, whether contact details were removed, ordering sentences removed)."""
    cleaned, took, removed = rules.clean_form(form)
    projects = await _projects(session, form.project_ids, user_id)
    return cleaned, rules.sources(cleaned, projects), took, removed


async def _core_choices(session: AsyncSession, names: list[str], vectors: Embedder) -> list[CoreChoice]:
    matches = await core_repo.find_cores(session, names, vectors)
    if all(m.kind == "none" for m in matches):
        return [CoreChoice() for _ in names]
    published = await core_repo.current_cores(session)

    def option(subject: str) -> CoreOption:
        core = published[subject]
        return CoreOption(subject=subject, title=core.core.title, version=core.version, published_on=core.published_on,
                          covers=core.core.covers, not_covered=core.core.not_covered)

    return [CoreChoice(kind=m.kind, options=[option(s) for s in m.subjects if s in published]) for m in matches]


def _one_per_core(subjects: list[Suggestion]) -> list[Suggestion]:
    """Two names that match the same prepared subject are one subject: the first is kept."""
    taken: set[str] = set()
    out = []
    for subject in subjects:
        if subject.core.kind == "matched" and subject.core.options:
            core = subject.core.options[0].subject
            if core in taken:
                continue
            taken.add(core)
        out.append(subject)
    return out


@router.post("/find", response_model=FoundSubjects, dependencies=[Depends(rate_limit("job"))])
async def find_subjects(
    body: FindSubjects,
    x_llm_key: Annotated[str | None, Header(alias="X-LLM-Key")] = None,
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
    vectors: Embedder = Depends(embedder),
) -> FoundSubjects:
    """The subjects this form asks for, each with its reason in the learner's own words. Nothing is stored."""
    provider = _provider(x_llm_provider)
    form, texts, took, removed = await _read_form(session, body.form, user_id)
    if not texts and not form.wanted:
        raise HTTPException(status_code=400, detail=EMPTY)
    suggested, asked_model = [], 0
    if texts:
        if not x_llm_key:
            raise HTTPException(status_code=400, detail=NO_KEY)
        model = agent.Model(provider=provider, api_key=x_llm_key)
        try:
            suggested, asked_model = (await agent.find(model, texts, form.goal, form.wanted)).subjects, 1
        except LLMError as err:
            status = {"auth": 401, "rate_limit": 429, "quota_exhausted": 429}.get(err.kind, 502)
            raise HTTPException(status_code=status, detail=str(err).replace(x_llm_key, "[key]")) from None
        if not rules.usable(suggested, form, texts):          # nothing to show: the light model is asked once more
            asked_model = 2
            try:
                suggested = (await agent.find(model, texts, form.goal, form.wanted)).subjects or suggested
            except LLMError:
                pass                                          # the first answer was a good answer with nothing in it
    published = await core_repo.current_cores(session) if texts and get_settings().subject_cores else {}
    cores = [[c.core.title, *c.core.accepted_names] for c in published.values()]
    found, no_reason, over = rules.collect(form, suggested, texts, most=get_limits().subjects.max_subjects, cores=cores)
    choices = await _core_choices(session, [s.name for s in found], vectors)
    found = _one_per_core([s.model_copy(update={"core": c}) for s, c in zip(found, choices)])
    personal_part = bool(texts)
    nothing = personal_part and all(s.reason_from == "asked" for s in found)
    return FoundSubjects(subjects=found, personal=personal_part, contacts_removed=took, model_calls=asked_model, nothing_found=nothing,
                         calls=rules.calls(get_limits().subjects, new_planner=get_settings().new_planner, personal=personal_part),
                         left_out=LeftOut(no_reason=no_reason, over_limit=over, instructions=removed))


@router.post("/match", response_model=MatchedSubject, dependencies=[Depends(rate_limit("job"))])
async def match_subject(
    body: MatchSubject,
    _user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
    vectors: Embedder = Depends(embedder),
) -> MatchedSubject:
    """"Add a subject": is the name usable, is it already on the list, and is there a prepared core for it? No model call."""
    cleaned, _, _ = rules.clean_form(PlanForm(wanted=[body.name]))
    name = rules.valid_name(cleaned.wanted[0]) if cleaned.wanted else None
    if name is None:
        raise HTTPException(status_code=400, detail=BAD_NAME)
    same = next((other for other in body.existing if rules.same_name(other, name)), None)
    if same:
        return MatchedSubject(duplicate_of=same)
    choices = await _core_choices(session, [name, *body.existing], vectors)
    mine = choices[0]
    if mine.kind == "matched":
        core = mine.options[0].subject
        for other, choice in zip(body.existing, choices[1:]):
            if choice.kind == "matched" and choice.options[0].subject == core:
                return MatchedSubject(duplicate_of=other)
    return MatchedSubject(subject=Suggestion(name=name, reason_from="added", core=mine))


def _checked(chosen: ChosenSubject, texts: list[rules.Source]) -> dict | None:
    """One row of the screen as it may be stored: the name checked, and a quoted reason only if the words are really in the form."""
    name = rules.valid_name(chosen.name)
    if name is None:
        return None
    reason, quote, project, usual_for = chosen.reason_from, "", "", ""
    if reason == "usual":
        usual_for = rules.role_named(chosen.usual_for, texts)
        reason = "usual" if usual_for else "added"
    elif reason not in ("asked", "added"):
        where = rules.find_quote(chosen.quote, texts)
        if where is None:
            reason = "added"
        else:
            reason, quote, project = where.reason_from, " ".join(chosen.quote.split())[:300], where.project
    return {"name": name, "reason_from": reason, "quote": quote, "project": project, "usual_for": usual_for, "level": chosen.level,
            "ticked": chosen.ticked}


@router.post("/build", status_code=202, response_model=SubjectBuilt, dependencies=[Depends(rate_limit("job"))])
async def build_subjects(
    body: BuildSubjects,
    background: BackgroundTasks,
    x_llm_key: Annotated[str | None, Header(alias="X-LLM-Key")] = None,
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
    vectors: Embedder = Depends(embedder),
) -> SubjectBuilt:
    """One roadmap with a stage for every chosen subject. Prepared subjects are copied now; the others are planned by a background job."""
    provider = _provider(x_llm_provider)
    form, texts, _, _ = await _read_form(session, body.form, user_id)
    today = date.today()
    if form.deadline and rules.deadline_days(form, today) is None:
        raise HTTPException(status_code=400, detail=DATE_PASSED)
    rows, asked = [], []
    for subject in body.subjects[:MOST_SUBJECTS_STORED]:
        row = _checked(subject, texts)
        if row and not any(rules.same_name(row["name"], other["name"]) for other in rows):
            rows.append(row)
            asked.append(subject.use_core)
    wanted = [(row, use) for row, use in zip(rows, asked) if body.scope == "complete" or row["ticked"]]
    wanted = wanted[:get_limits().subjects.max_subjects]
    if not wanted:
        raise HTTPException(status_code=400, detail=NOT_TICKED)

    chosen, cores = [], set()                # (row, the prepared subject to copy or None)
    for row, use in wanted:
        match = await core_repo.find_core(session, row["name"], vectors)
        if use and use not in match.subjects:
            raise HTTPException(status_code=400, detail=NOT_OFFERED)
        core = match.subjects[0] if match.kind == "matched" else use
        if core is None:
            chosen.append((row, None))
        elif core not in cores:              # two names for one prepared subject: it is added once
            cores.add(core)
            chosen.append((row, core))
    needs_job = bool(texts) or any(core is None for _, core in chosen)
    if needs_job and not x_llm_key:
        raise HTTPException(status_code=400, detail=NO_KEY)

    await quota.admit(session, user_id, "roadmap")          # one roadmap of the day, however many subjects; also refuses while a job runs
    intake = stage_rules.roadmap_intake(form, [(row["name"], row["level"]) for row, _ in chosen], today)
    published = await core_repo.current_cores(session) if cores else {}
    names = [published[core].core.title if core else row["name"] for row, core in chosen]
    title = ", ".join(names) if len(names) <= 3 else f"{', '.join(names[:3])} and {len(names) - 3} more"
    planner = area_planner.NAME if get_settings().new_planner else "architect"
    roadmap_id = await stages_repo.create_roadmap(session, user_id, title=title, topics=names, intake_json=intake.model_dump_json(),
                                                  planner=planner)
    slugs = set(cores)
    for number, (row, core) in enumerate(chosen):
        personal_state = {"state": "pending"} if texts else None
        if core is None:
            slug = stage_rules.stage_slug(row["name"], slugs)
            slugs.add(slug)
            plan = {"subject": row["name"], "listed": number} | ({"personal": personal_state} if personal_state else {})
            await stages_repo.add_stage(session, roadmap_id, slug=slug, title=row["name"], position=number + 1, level=row["level"],
                                        reason=_reason(row), plan=plan)
        else:
            slug = core
            try:
                await core_repo.copy_core(session, user_id, core, roadmap_id)
            except core_repo.CoreRefused as err:
                raise HTTPException(status_code=409, detail=str(err)) from None
            patch = {"listed": number, "subject": row["name"]} | ({"personal": personal_state} if personal_state else {})
            await stages_repo.set_stage(session, roadmap_id, slug, patch=patch)
            own = await subjects_repo.topics(session, roadmap_id, slug)
            said = personal.known([(t["slug"], t["title"]) for t in own], form.known_topics)
            for topic in own:
                if topic["slug"] in said:
                    await subjects_repo.add_note(session, topic["id"], {"kind": "known", "reason_from": "known", "quote": said[topic["slug"]]})
        row["stage"] = slug

    analysis = {"scope": body.scope, "subjects": rows}
    if body.writer == "chat" and any(core is None for _, core in chosen):          # prepared subjects alone need no writer
        analysis["writer"] = "chat"
    if texts:
        analysis["texts"] = [{"reason_from": t.reason_from, "text": t.text, "project": t.project} for t in texts]
    await subjects_repo.save_analysis(session, roadmap_id, analysis)
    job_id = await subjects_repo.create_job(session, roadmap_id, user_id) if needs_job else None
    await stages_repo.set_status(session, roadmap_id)
    await session.commit()
    if job_id:
        background.add_task(run_build_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, provider=provider, api_key=x_llm_key)
    return SubjectBuilt(roadmap_id=roadmap_id, job_id=job_id, stages=len(chosen))


def _reason(row: dict) -> str:
    return row["quote"] or (f"usual for {row['usual_for']}" if row["usual_for"] else "")


def _personal_state(stage: dict, building: bool, job_id: UUID | None) -> PersonalState:
    stored = stage["plan"].get("personal")
    if not stored:
        return PersonalState()
    state = PersonalState(state=stored["state"], raised=stored.get("raised", 0), added=stored.get("added", 0), job_id=job_id,
                          error=stored.get("error") or None)
    if state.state == "pending" and not building and stage["state"] == "ready":
        state.state = "failed"                                        # the job ended without saying so (a stop, a server restart)
    return state


async def _built(session: AsyncSession, roadmap_id: UUID, user_id: str) -> dict:
    """The caller's own roadmap made with the form, or 404."""
    access = await repo.roadmap_access(session, roadmap_id, user_id)
    if access is None or not access.is_owner or access.is_project:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    built = await subjects_repo.load_built(session, roadmap_id, user_id)
    if built is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return built


@router.get("/plans/{roadmap_id}", response_model=PlanAnswer, dependencies=[Depends(rate_limit("read"))])
async def get_plan(
    roadmap_id: UUID,
    user_id: str = Depends(current_user_id),
    session: AsyncSession = Depends(ready),
) -> PlanAnswer:
    """What the subject form made: every subject with its reason and state, the personal part, and what can be done next."""
    access = await repo.roadmap_access(session, roadmap_id, user_id)
    if access is None or not access.is_owner or access.is_project:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    built = await subjects_repo.load_built(session, roadmap_id, user_id)
    if built is None:
        return PlanAnswer()
    analysis, job = built["analysis"], built["job"]
    active = await stages_repo.active_jobs(session, roadmap_id)
    building = any(j["kind"] == "build_stages" for j in active)
    counts = await stages_repo.stage_counts(session, roadmap_id)
    titles = {stage["slug"]: stage["title"] for stage in built["stages"]}
    rows = {row.get("stage"): row for row in analysis["subjects"] if row.get("stage")}
    subjects, personal_states, pause = [], [], ""
    for stage in built["stages"]:
        row = rows.get(stage["slug"]) or {"name": stage["title"], "reason_from": "added", "quote": "", "project": "", "level": stage["level"]}
        state = stage_rules.shown_state(stage["state"], building)
        topics, written, _ = counts.get(stage["slug"], (0, 0, 0))
        prepared = None
        if "core" in stage["plan"]:
            copy = stage["plan"]["core"]
            stored = await core_repo.load_version(session, copy["subject"], copy["version"])
            if stored:
                prepared = Prepared(subject=stored.subject, title=stored.core.title, version=stored.version, published_on=stored.published_on)
        fitted = _personal_state(stage, building, job["id"] if job else None)
        personal_states.append(fitted)
        if state == "paused":
            pause = pause or stage["plan"].get("pause") or ("stopped" if job and repo.split_error(job["error"])[0] == "stopped" else "")
        shared = [SharedTopic(title=i["title"], with_title=i["with_title"], stage=titles.get(i["stage"], ""))
                  for i in stage["plan"].get("shared", []) if "title" in i]
        subjects.append(PlanSubject(state=state, stage=stage["slug"], title=stage["title"], error=stage["plan"].get("error") or "",
                                    basic=bool(stage["basic"]), prepared=prepared, personal=fitted, topics=topics, written=written,
                                    shared=shared, usual_for=row.get("usual_for", ""),
                                    **{k: row[k] for k in ("name", "reason_from", "quote", "project", "level")}))
    subjects += [PlanSubject(state="not_chosen", usual_for=row.get("usual_for", ""),
                             **{k: row[k] for k in ("name", "reason_from", "quote", "project", "level")})
                 for row in analysis["subjects"] if not row.get("stage")]

    states = [p.state for p in personal_states]
    together = PersonalState(
        # "pending" only while a build runs: a paused roadmap's later stages get their part when they are planned
        state="pending" if "pending" in states and building else "failed" if "failed" in states else "done" if "done" in states else "none",
        raised=sum(p.raised for p in personal_states), added=sum(p.added for p in personal_states),
        job_id=job["id"] if job else None, error=next((p.error for p in personal_states if p.error), None))
    if together.state == "failed" and not together.error and job:
        together.error = repo.split_error(job["error"])[1] or None
    notes, prepared_concepts, module_id = await subjects_repo.notes_of(session, roadmap_id)
    intake = built["intake"]
    days = intake.get("deadline_days")
    plan = Plan(
        scope=analysis["scope"], writer=analysis.get("writer", "studygraph"), subjects=subjects, personal=together, module_id=module_id, prepared_concepts=prepared_concepts,
        notes={concept: [TopicNote.model_validate(n) for n in entries] for concept, entries in notes.items()},
        job=BuildJob(id=job["id"], status=job["status"]) if job else None,
        writing={j["stage_slug"]: j["id"] for j in active if j["kind"] == "write_notes" and j["stage_slug"]},
        can_continue=not building and (any(s["state"] != "ready" for s in built["stages"]) or together.state == "failed"),
        pause=pause,
        hours_planned=round(sum(minutes for _, _, minutes in counts.values()) / 60),
        hours_available=round(intake.get("weekly_hours", 0) * days / 7) if days else None)
    return PlanAnswer(plan=plan)


@router.post("/plans/{roadmap_id}/continue", status_code=202, response_model=SubjectBuilt, dependencies=[Depends(rate_limit("job"))])
async def continue_build(
    roadmap_id: UUID,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    body: ContinueBuild | None = None,
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
) -> SubjectBuilt:
    """"Continue" (and "Try again"): plan the subjects that are waiting, paused or failed, and add personal parts that failed."""
    provider = _provider(x_llm_provider)
    await require_writable(session, roadmap_id, user_id)
    built = await _built(session, roadmap_id, user_id)
    if any(j["kind"] == "build_stages" for j in await stages_repo.active_jobs(session, roadmap_id)):
        raise HTTPException(status_code=409, detail=BUSY)
    failed = [s for s in built["stages"] if s["plan"].get("personal", {}).get("state") in ("pending", "failed")]
    if not failed and all(s["state"] == "ready" for s in built["stages"]):
        raise HTTPException(status_code=409, detail=NOTHING_TO_CONTINUE)
    await quota.admit(session, user_id, "build_stages")
    job_id = await subjects_repo.create_job(session, roadmap_id, user_id)
    for stage in failed:
        await subjects_repo.set_personal(session, roadmap_id, stage["slug"], {"state": "pending"})
    await stages_repo.set_status(session, roadmap_id)
    await session.commit()
    background.add_task(run_build_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, provider=provider, api_key=x_llm_key,
                        light=bool(body and body.light))
    return SubjectBuilt(roadmap_id=roadmap_id, job_id=job_id, stages=len(built["stages"]))


@router.post("/plans/{roadmap_id}/stop", response_model=SubjectBuilt, dependencies=[Depends(rate_limit("job"))])
async def stop_build(
    roadmap_id: UUID,
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
) -> SubjectBuilt:
    """"Stop": the running build and notes jobs write nothing more. What is finished stays, and "Continue" goes on later."""
    await require_writable(session, roadmap_id, user_id)
    built = await _built(session, roadmap_id, user_id)
    if await stages_repo.stop_jobs(session, roadmap_id):
        for stage in built["stages"]:
            if stage["state"] == "planning":
                await stages_repo.set_stage(session, roadmap_id, stage["slug"], state="paused",
                                            patch={"pause": "stopped", "error": stages_repo.STOPPED})
        await stages_repo.set_status(session, roadmap_id)
        await session.commit()
    return SubjectBuilt(roadmap_id=roadmap_id, stages=len(built["stages"]))


@router.post("/plans/{roadmap_id}/stages/{stage}/notes", status_code=202, response_model=SubjectBuilt,
             dependencies=[Depends(rate_limit("job"))])
async def write_stage_notes(
    roadmap_id: UUID,
    stage: str,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
) -> SubjectBuilt:
    """The notes of one planned stage, asked for when it is first opened. Nothing to write, or already being written: no new job."""
    provider = _provider(x_llm_provider)
    await require_writable(session, roadmap_id, user_id)
    built = await _built(session, roadmap_id, user_id)
    row = next((s for s in built["stages"] if s["slug"] == stage), None)
    if row is None:
        raise HTTPException(status_code=404, detail=NO_STAGE)
    if row["state"] != "ready":
        raise HTTPException(status_code=409, detail=NOT_PLANNED_YET)
    topics, written, _ = (await stages_repo.stage_counts(session, roadmap_id)).get(stage, (0, 0, 0))
    if "outline" not in row["plan"] or written >= topics:
        return SubjectBuilt(roadmap_id=roadmap_id)
    if built["analysis"].get("writer") == "chat":
        raise HTTPException(status_code=409, detail=CHAT_WRITES)
    for job in await stages_repo.active_jobs(session, roadmap_id):
        if job["kind"] == "write_notes" and job["stage_slug"] == stage:
            return SubjectBuilt(roadmap_id=roadmap_id, job_id=job["id"])
    if await repo.has_active_job(session, roadmap_id, besides_builds=True):
        raise HTTPException(status_code=409, detail=BUSY)
    await quota.admit(session, user_id, "write_notes")
    job_id = await stages_repo.create_notes_job(session, roadmap_id, user_id, stage)
    await session.commit()
    background.add_task(run_notes_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, stage=stage, provider=provider,
                        api_key=x_llm_key)
    return SubjectBuilt(roadmap_id=roadmap_id, job_id=job_id)
