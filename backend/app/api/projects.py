"""
projects.py - a learner's own projects and the interview questions about them: the routes under /projects.

Why this file exists:
- A project is private: every route takes the caller's id and a project that is not theirs is simply "not found".
- Anything that reads GitHub or calls a model needs an invited caller and counts against the per-minute and daily limits.
- What the learner types is cleaned of secrets and contact details before it is stored.
- Every route answers 503 while the server setting PROJECTS_ENABLED is off (the default), and before the database has the tables (migration 014).
"""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import quota
from app.agents import projects as agent
from app.algorithms import chains, claims, project_links, redact
from app.api.deps import current_user_id, invited_user_id
from app.api.throttle import rate_limit
from app.db import erase_repo, project_repo, repo
from app.db.session import get_session
from app.ingestion import github
from app.limits import get_limits
from app.llm.gateway import LLMError, load_models
from app.pipeline.project_runner import run_project_job
from app.schemas.projects import (ChainView, FindingView, JobState, MoreQuestions, MyReason, NewProject, ProjectCreated, ProjectList,
                                  ProjectSummary, ProjectView, QuestionView, RepoChoice, RepoList, SecretSeen)
from app.settings import get_settings

NOT_FOUND = "Project not found."
NOT_READY = "Projects are not switched on yet on this server."
BUSY = "This project is still being worked on."
NOTHING_LEFT = "Every chain of questions is written."
NOT_ADDED = "The rewritten answer added things you did not say, so your old answer was kept."
GITHUB_STATUS = {"bad_name": 400, "not_found": 404, "private": 403, "rate_limit": 429, "unavailable": 502}


def switched_on() -> None:
    """The server's switch for Projects. On the router, so it also covers a route added later, before anything else is looked at."""
    if not get_settings().projects_enabled:
        raise HTTPException(status_code=503, detail=NOT_READY)


router = APIRouter(prefix="/projects", tags=["projects"], dependencies=[Depends(switched_on)])


def github_client() -> github.GitHubClient:
    return github.GitHubClient()


def _github_error(err: github.GitHubError) -> HTTPException:
    headers = {"Retry-After": str(err.retry_after or 600)} if err.kind == "rate_limit" else None
    return HTTPException(status_code=GITHUB_STATUS.get(err.kind, 409), detail=str(err), headers=headers)


def _provider(name: str) -> str:
    provider = name.strip().lower()
    if provider not in load_models():
        raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not configured yet.")
    return provider


async def ready(session: AsyncSession = Depends(get_session)) -> AsyncSession:
    if not await erase_repo.is_ready(session):
        raise HTTPException(status_code=503, detail=NOT_READY)
    return session


async def _own(session: AsyncSession, project_id: UUID, user_id: str) -> dict:
    project = await project_repo.load(session, project_id, user_id)
    if project is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return project


@router.get("/repos", response_model=RepoList, dependencies=[Depends(rate_limit("job"))])
async def list_repos(username: str, user_id: str = Depends(invited_user_id), client: github.GitHubClient = Depends(github_client)) -> RepoList:
    """The public repositories of a GitHub user, to pick from. One request to GitHub."""
    try:
        repos = await client.list_repos(username)
    except github.GitHubError as err:
        raise _github_error(err) from None
    finally:
        await client.close()
    return RepoList(repos=[RepoChoice(**vars(r)) for r in repos])


@router.get("", response_model=ProjectList, dependencies=[Depends(rate_limit("read"))])
async def list_projects(user_id: str = Depends(current_user_id), session: AsyncSession = Depends(ready)) -> ProjectList:
    rows = await project_repo.listing(session, user_id)
    return ProjectList(max_projects=get_limits().projects.max_projects,
                       projects=[ProjectSummary(id=r["id"], name=r["name"], kind=r["kind"], repo_url=r["repo_url"], questions=r["questions"],
                                                created_at=r["created_at"].isoformat()) for r in rows])


async def _start(session: AsyncSession, background: BackgroundTasks, *, project_id: UUID, roadmap_id: UUID, user_id: str, provider: str,
                 api_key: str, chain: str | None = None) -> ProjectCreated:
    """Insert the job, commit, and run it behind the answer. The caller has admitted it."""
    job_id = await project_repo.create_job(session, roadmap_id, user_id, project_id)
    await session.commit()
    background.add_task(run_project_job, job_id=job_id, roadmap_id=roadmap_id, project_id=project_id, user_id=user_id, provider=provider,
                        api_key=api_key, chain=chain)
    return ProjectCreated(project_id=project_id, job_id=job_id)


@router.post("", status_code=202, response_model=ProjectCreated, dependencies=[Depends(rate_limit("job"))])
async def create_project(
    body: NewProject,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
) -> ProjectCreated:
    """Add a project from a public repository or from a description, and start writing its questions."""
    provider = _provider(x_llm_provider)
    if body.kind == "repo":
        try:
            owner, name = github.parse_repo(body.repo)
        except github.GitHubError as err:
            raise _github_error(err) from None
        title, url = f"{owner}/{name}", f"https://github.com/{owner}/{name}"
        note, answers = redact.clean_own_words(body.my_part), {}
    else:
        title, url, note = redact.clean_own_words(body.name)[:120], None, ""
        answers = {key: redact.clean_own_words(value) for key, value in body.answers.model_dump().items()}
        if not title or not all(answers[key] for key in ("problem", "my_part", "tools_and_why")):
            raise HTTPException(status_code=400, detail="Give the project a name and answer the first three questions in words.")
    await quota.admit(session, user_id, "project_questions")          # takes the learner's lock, so the count below cannot race
    most = get_limits().projects.max_projects
    if await project_repo.count_standalone(session, user_id) >= most:
        raise HTTPException(status_code=409, detail=f"You can keep {most} projects. Delete one on the My data page to add another.")
    project_id, roadmap_id = await project_repo.create_project(session, user_id, kind=body.kind, name=title, repo_url=url, my_part=note,
                                                               answers=answers)
    return await _start(session, background, project_id=project_id, roadmap_id=roadmap_id, user_id=user_id, provider=provider, api_key=x_llm_key)


def _question_view(row: dict) -> QuestionView:
    return QuestionView(id=row["id"], question=row["question"], answer=row["answer"], interviewer_checks=row["checks"],
                        common_mistake=row["mistake"], label=row["label"], links=row["links"], my_reason=row["my_reason"] or None,
                        can_give_reason=row["chain"] in chains.WHY_CHAINS)


@router.get("/{project_id}", response_model=ProjectView, dependencies=[Depends(rate_limit("read"))])
async def get_project(project_id: UUID, user_id: str = Depends(current_user_id), session: AsyncSession = Depends(ready)) -> ProjectView:
    project = await _own(session, project_id, user_id)
    rows = await project_repo.questions(session, project_id)
    latest = await project_repo.latest_job(session, project_id, project["roadmap_id"], user_id)
    job = await repo.get_job(session, latest.id, user_id) if latest else None
    limits, found = get_limits().projects, project["findings"]

    def view(f) -> FindingView:
        kind, url, commit = project["kind"], project["repo_url"], project["commit_sha"]
        return FindingView(id=f.id, kind=f.kind, name=f.name, quote=f.quote, link=project_links.link(kind, url, commit, f),
                           reason_quote=f.reason.quote if f.reason else "",
                           reason_link=project_links.link(kind, url, commit, f.reason) if f.reason else None)

    by_chain = {c: [r for r in rows if r["chain"] == c] for c in chains.CHAIN_IDS}
    return ProjectView(
        id=project["id"], name=project["name"], kind=project["kind"], repo_url=project["repo_url"], commit=project["commit_sha"],
        my_part=project["my_part"],
        job=None if job is None else JobState(id=job.id, status=job.status, stage=job.stage or "", error=job.error),
        files_read=found.read.files, secrets=[SecretSeen(**s) for s in found.read.secrets], dropped_quotes=found.read.dropped_quotes,
        findings=[view(f) for f in found.findings],
        chains=[ChainView(id=c, title=chains.TITLES[c], questions=[_question_view(r) for r in by_chain[c]],
                          more_allowed=bool(by_chain[c]) and len(by_chain[c]) < limits.max_questions_per_chain) for c in chains.CHAIN_IDS],
        complete=all(by_chain.values()),
        more_github_requests=len(found.read.blobs))


async def _restart(session: AsyncSession, project: dict, user_id: str) -> None:
    """The two checks before another job on an existing project."""
    latest = await project_repo.latest_job(session, project["id"], project["roadmap_id"], user_id)
    if latest and latest.status in ("queued", "running") and await repo.has_active_job(session, project["roadmap_id"]):
        raise HTTPException(status_code=409, detail=BUSY)
    await quota.admit(session, user_id, "project_questions")


@router.post("/{project_id}/continue", status_code=202, response_model=ProjectCreated, dependencies=[Depends(rate_limit("job"))])
async def continue_project(
    project_id: UUID,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
) -> ProjectCreated:
    """Write what is still missing after a job that stopped."""
    provider = _provider(x_llm_provider)
    project = await _own(session, project_id, user_id)
    if {r["chain"] for r in await project_repo.questions(session, project_id)} >= set(chains.CHAIN_IDS):
        raise HTTPException(status_code=409, detail=NOTHING_LEFT)
    await _restart(session, project, user_id)
    return await _start(session, background, project_id=project_id, roadmap_id=project["roadmap_id"], user_id=user_id, provider=provider,
                        api_key=x_llm_key)


@router.post("/{project_id}/questions", status_code=202, response_model=ProjectCreated, dependencies=[Depends(rate_limit("job"))])
async def more_questions(
    project_id: UUID,
    body: MoreQuestions,
    background: BackgroundTasks,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
) -> ProjectCreated:
    """"Generate more": up to five new questions for one chain."""
    provider = _provider(x_llm_provider)
    project = await _own(session, project_id, user_id)
    if not project["findings"].findings:
        raise HTTPException(status_code=409, detail="Nothing has been found in this project yet.")
    most = get_limits().projects.max_questions_per_chain
    if sum(r["chain"] == body.chain for r in await project_repo.questions(session, project_id)) >= most:
        raise HTTPException(status_code=409, detail=f"This chain already has {most} questions.")
    await _restart(session, project, user_id)
    return await _start(session, background, project_id=project_id, roadmap_id=project["roadmap_id"], user_id=user_id, provider=provider,
                        api_key=x_llm_key, chain=body.chain)


@router.post("/{project_id}/questions/{question_id}/reason", response_model=QuestionView, dependencies=[Depends(rate_limit("job"))])
async def my_real_reason(
    project_id: UUID,
    question_id: UUID,
    body: MyReason,
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    user_id: str = Depends(invited_user_id),
    session: AsyncSession = Depends(ready),
) -> QuestionView:
    """Rewrite one answer around the learner's own reason. One call to the light model, while the learner waits."""
    provider = _provider(x_llm_provider)
    project = await _own(session, project_id, user_id)
    row = next((r for r in await project_repo.questions(session, project_id) if r["id"] == question_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="Question not found.")
    if row["chain"] not in chains.WHY_CHAINS:
        raise HTTPException(status_code=409, detail="A reason can be added to questions about your design choices.")
    reason = redact.clean_own_words(body.reason)
    if len(reason) < 3:
        raise HTTPException(status_code=400, detail="Write your reason in words.")
    found = project["findings"]
    wanted = {link.get("finding") for link in row["links"]}
    finding = next((f for f in found.findings if f.id in wanted), None)
    await session.commit()                                   # no transaction is held open while the model answers
    try:
        answer = await agent.rewrite(agent.Model(provider=provider, api_key=x_llm_key, patience="interactive"), row["question"], finding,
                                     row["answer"], reason)
    except LLMError as err:
        status = {"auth": 401, "rate_limit": 429, "quota_exhausted": 429}.get(err.kind, 502)
        raise HTTPException(status_code=status, detail=str(err).replace(x_llm_key, "[key]")) from None
    shown = [reason] + ([finding.quote] + ([finding.reason.quote] if finding.reason else []) if finding else [])
    known = claims.known_from(shown, found.read.has_tests)
    known.numbers |= set(found.read.numbers)
    known.phrases |= set(found.read.phrases)
    stated = " ".join([reason] + ([finding.reason.quote] if finding and finding.reason else []))
    answer = claims.clean(answer, known, reason=stated)[0]
    if len(answer) < 20:
        raise HTTPException(status_code=422, detail=NOT_ADDED)
    await project_repo.set_reason(session, project_id, question_id, answer=answer[:2500], my_reason=reason)
    await session.commit()
    return _question_view(row | {"answer": answer[:2500], "my_reason": reason})
