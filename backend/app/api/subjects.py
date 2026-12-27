"""
subjects.py - the subject form of "New roadmap": find the subjects a learner needs, let them choose, build one. Routes under /subjects.

Why this file exists:
- "Find" stores nothing: it cleans the form, asks the model once (only if there is free text to read) and keeps a suggestion only when code finds
  its words in the form, or (for "usual for" a role) the role's name.
- "Build" makes ONE roadmap for ONE subject (several subjects together come later). A subject with a prepared core is copied; any other goes
  through the same planner as before.
- Every route answers 503 while the server setting SUBJECTS_ENABLED is off (the default), and before the database has the tables (migration 014).
"""
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import quota
from app.agents import subjects as agent
from app.algorithms import personal, subjects as rules
from app.api.access import NOT_FOUND, require_writable
from app.api.deps import current_user_id, invited_user_id
from app.api.throttle import rate_limit
from app.db import core_repo, erase_repo, project_repo, repo, subjects_repo
from app.db.session import get_session
from app.ingestion.embedder import Embedder
from app.limits import get_limits
from app.llm.gateway import LLMError, load_models
from app.pipeline.personal_runner import run_personal_job
from app.pipeline.resolve_runner import get_embedder
from app.pipeline.runner import run_generate_job
from app.schemas.subjects import (BuildSubjects, ChosenSubject, CoreChoice, CoreOption, FindSubjects, FoundSubjects, LeftOut, MatchedSubject,
                                  MatchSubject, PersonalState, Plan, PlanAnswer, PlanForm, PlanSubject, Prepared, SubjectBuilt, Suggestion,
                                  TopicNote)
from app.settings import get_settings

NOT_READY = "The subject form is not switched on yet on this server."
EMPTY = "Tell us something first: your goal in your own words, a role, a job description, or a subject you want."
NO_KEY = "Add your model key in Settings first."
BAD_NAME = "That does not look like a subject's name. Use a few words, such as Operating Systems."
NO_PROJECTS = "Projects are not switched on on this server."
DATE_PASSED = "The date you chose has passed. Pick a later one, or leave it empty."
NOT_TICKED = "Tick the subject you want built first."
NOT_OFFERED = "That prepared subject was not offered for this one."
NOTHING_TO_RETRY = "There is nothing to add to this roadmap."
BUSY = "Another job for this roadmap is still running."
MOST_SUBJECTS_STORED = 20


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
    suggested = []
    if texts:
        if not x_llm_key:
            raise HTTPException(status_code=400, detail=NO_KEY)
        try:
            answer = await agent.find(agent.Model(provider=provider, api_key=x_llm_key), texts, form.goal, form.wanted)
        except LLMError as err:
            status = {"auth": 401, "rate_limit": 429, "quota_exhausted": 429}.get(err.kind, 502)
            raise HTTPException(status_code=status, detail=str(err).replace(x_llm_key, "[key]")) from None
        suggested = answer.subjects
    found, no_reason, over = rules.collect(form, suggested, texts, most=get_limits().subjects.max_subjects)
    choices = await _core_choices(session, [s.name for s in found], vectors)
    found = _one_per_core([s.model_copy(update={"core": c}) for s, c in zip(found, choices)])
    personal_part = bool(texts)
    return FoundSubjects(subjects=found, personal=personal_part, contacts_removed=took, model_calls=1 if texts else 0,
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
async def build_subject(
    body: BuildSubjects,
    background: BackgroundTasks,
    x_llm_key: Annotated[str | None, Header(alias="X-LLM-Key")] = None,
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
    vectors: Embedder = Depends(embedder),
) -> SubjectBuilt:
    """Make the roadmap of one chosen subject: copy the prepared core, or plan it. What was chosen is kept with the roadmap."""
    provider = _provider(x_llm_provider)
    form, texts, _, _ = await _read_form(session, body.form, user_id)
    today = date.today()
    if form.deadline and rules.deadline_days(form, today) is None:
        raise HTTPException(status_code=400, detail=DATE_PASSED)
    rows = [row for row in (_checked(s, texts) for s in body.subjects[:MOST_SUBJECTS_STORED]) if row]
    build = next((row for row in rows if rules.same_name(row["name"], body.build)), None)
    if build is None or (body.scope == "some" and not build["ticked"]):
        raise HTTPException(status_code=400, detail=NOT_TICKED)

    match = await core_repo.find_core(session, build["name"], vectors)
    if body.use_core and body.use_core not in match.subjects:
        raise HTTPException(status_code=400, detail=NOT_OFFERED)
    core = match.subjects[0] if match.kind == "matched" else body.use_core
    needs_model = core is None or bool(texts)
    if needs_model and not x_llm_key:
        raise HTTPException(status_code=400, detail=NO_KEY)
    analysis = {"scope": body.scope, "built": build["name"], "subjects": rows}
    intake = rules.intake_for(form, build["name"], build["level"], today)

    if core is None:
        await quota.admit(session, user_id, "roadmap")
        roadmap_id, job_id = await repo.create_roadmap_and_job(session, user_id, intake)
        await subjects_repo.save_analysis(session, roadmap_id, analysis)
        await session.commit()
        background.add_task(run_generate_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, intake=intake, provider=provider,
                            api_key=x_llm_key)
        return SubjectBuilt(roadmap_id=roadmap_id, job_id=job_id)

    await quota.admit(session, user_id, "roadmap")
    try:
        copied = await core_repo.copy_core(session, user_id, core)
    except core_repo.CoreRefused as err:
        raise HTTPException(status_code=409, detail=str(err)) from None
    roadmap_id = UUID(copied.roadmap_id)
    await subjects_repo.set_intake(session, roadmap_id, intake.model_dump_json())
    own = await subjects_repo.topics(session, roadmap_id, core)
    said = personal.known([(t["slug"], t["title"]) for t in own], form.known_topics)
    for topic in own:
        if topic["slug"] in said:
            await subjects_repo.add_note(session, topic["id"], {"kind": "known", "reason_from": "known", "quote": said[topic["slug"]]})
    job_id = None
    if texts:
        await quota.admit(session, user_id, "build_stages")
        job_id = await subjects_repo.create_job(session, roadmap_id, user_id)
        analysis["texts"] = [{"reason_from": t.reason_from, "text": t.text, "project": t.project} for t in texts]
        await subjects_repo.set_personal(session, roadmap_id, core, {"state": "pending"})
    analysis["core"] = core
    await subjects_repo.save_analysis(session, roadmap_id, analysis)
    await session.commit()
    if job_id:
        background.add_task(run_personal_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, provider=provider, api_key=x_llm_key)
    return SubjectBuilt(roadmap_id=roadmap_id, job_id=job_id, prepared=True)


def _personal_state(stage: dict, job: dict | None) -> PersonalState:
    stored = stage["plan"].get("personal")
    if not stored:
        return PersonalState()
    state = PersonalState(state=stored["state"], raised=stored.get("raised", 0), added=stored.get("added", 0),
                          job_id=job["id"] if job else None)
    if state.state == "pending" and (job is None or job["status"] not in ("queued", "running")):
        state.state = "failed"                                        # the job ended without saying so (a server restart)
    if state.state == "failed" and job:
        state.error = repo.split_error(job["error"])[1]
    return state


@router.get("/plans/{roadmap_id}", response_model=PlanAnswer, dependencies=[Depends(rate_limit("read"))])
async def get_plan(
    roadmap_id: UUID,
    user_id: str = Depends(current_user_id),
    session: AsyncSession = Depends(ready),
) -> PlanAnswer:
    """What the subject form made: the subjects and their reasons, whether a prepared one was used, the state of the personal part."""
    access = await repo.roadmap_access(session, roadmap_id, user_id)
    if access is None or not access.is_owner or access.is_project:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    built = await subjects_repo.load_built(session, roadmap_id, user_id)
    if built is None:
        return PlanAnswer()
    analysis = built["analysis"]
    subjects = [PlanSubject(state="built" if s["name"] == analysis["built"] else
                            "later" if analysis["scope"] == "complete" or s["ticked"] else "not_chosen",
                            usual_for=s.get("usual_for", ""), **{k: s[k] for k in ("name", "reason_from", "quote", "project", "level")})
                for s in analysis["subjects"]]
    plan = Plan(scope=analysis["scope"], subjects=subjects)
    stage = next((s for s in built["stages"] if s["slug"] == analysis.get("core")), None)
    if stage:
        copy = stage["plan"]["core"]
        stored = await core_repo.load_version(session, copy["subject"], copy["version"])
        if stored:
            plan.prepared = Prepared(subject=stored.subject, title=stored.core.title, version=stored.version, published_on=stored.published_on)
        plan.personal = _personal_state(stage, built["job"])
        notes, prepared_concepts, module_id = await subjects_repo.notes_of(session, roadmap_id)
        plan.notes = {concept: [TopicNote.model_validate(n) for n in entries] for concept, entries in notes.items()}
        plan.prepared_concepts, plan.module_id = prepared_concepts, module_id
    return PlanAnswer(plan=plan)


@router.post("/plans/{roadmap_id}/personal", status_code=202, response_model=SubjectBuilt, dependencies=[Depends(rate_limit("job"))])
async def retry_personal(
    roadmap_id: UUID,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
) -> SubjectBuilt:
    """"Personal part not added yet: try again"."""
    provider = _provider(x_llm_provider)
    await require_writable(session, roadmap_id, user_id)
    if await repo.has_active_job(session, roadmap_id):
        raise HTTPException(status_code=409, detail=BUSY)
    built = await subjects_repo.load_built(session, roadmap_id, user_id)
    stage = next((s for s in built["stages"] if s["plan"].get("personal", {}).get("state") in ("pending", "failed")), None) if built else None
    if stage is None:
        raise HTTPException(status_code=409, detail=NOTHING_TO_RETRY)
    await quota.admit(session, user_id, "build_stages")
    job_id = await subjects_repo.create_job(session, roadmap_id, user_id)
    await subjects_repo.set_personal(session, roadmap_id, stage["slug"], {"state": "pending"})
    await session.commit()
    background.add_task(run_personal_job, job_id=job_id, roadmap_id=roadmap_id, user_id=user_id, provider=provider, api_key=x_llm_key)
    return SubjectBuilt(roadmap_id=roadmap_id, job_id=job_id, prepared=True)
