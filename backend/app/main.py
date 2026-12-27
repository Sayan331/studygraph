"""
main.py - creates the FastAPI app: the entry point of the backend.

Why this file exists:
- Builds the `app` object that uvicorn runs.
- Sets CORS so only our frontend's address can call the API from a browser.
- Defines /health (server alive, which code and which sign-in mode) and /health/db (database reachable, pgvector on).
- Attaches the routers from app/api/.
"""
import logging

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import deps, jobs, keys, me, models, my_data, nodes, pack, projects, roadmaps, subjects
from app.api.throttle import rate_limit
from app.db import repo
from app.db.session import SessionLocal, check_database
from app.settings import get_settings
from app.version import started_version

settings = get_settings()

# Our own log lines (job stages, per-call model/finish/tokens; never keys) go to the terminal.
_log = logging.getLogger("studygraph")
if not _log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s", "%H:%M:%S"))
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)

started_version()          # remember which code this process loaded, before anything can change on disk

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """At startup, mark jobs left 'queued'/'running' by a previous process as 'needs_key' (their background task died with it). Only in
    production or with SWEEP_INTERRUPTED_JOBS=true (see settings). A database that cannot be reached must not stop the server from starting, so
    any error here is only logged."""
    if deps.auth_mode(settings) == "dev-bypass":
        logging.getLogger("studygraph").warning("DEV BYPASS IS ON (APP_ENV=local, ALLOW_DEV_BYPASS=true): requests without a login token act as DEV_USER_ID. Never on a deployed server.")
    invited = len(settings.allowed_emails_set)                       # a count only: the emails themselves are never logged
    logging.getLogger("studygraph").info("invite list: %d email(s)%s", invited, "" if invited else " (EMPTY: nobody can start work, only the sample is readable)")
    if settings.sweeps_at_startup:
        await _mark_interrupted_jobs()
    else:
        logging.getLogger("studygraph").info("startup job sweep is off (not production): unfinished jobs are left as they are")
    yield


async def _mark_interrupted_jobs() -> None:
    try:
        async with SessionLocal() as session, session.begin():
            count = await repo.interrupt_unfinished_jobs(session)
        if count:
            logging.getLogger("studygraph").warning("marked %d interrupted job(s) as needs_key", count)
    except Exception:
        logging.getLogger("studygraph").exception("could not check for interrupted jobs at startup")


app = FastAPI(
    lifespan=lifespan,
    title="StudyGraph API",
    version="0.1.0",
    description="Multi-agent system that turns a topic into an interview-ready study graph.",
)

# CORS: browsers may call this API only from the addresses in ALLOWED_ORIGINS.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=False,  # we send login tokens in a header, not cookies
    allow_methods=["*"],      # GET, POST, PUT, DELETE...
    allow_headers=["*"],      # needed for Authorization and X-LLM-Key headers
)

# Every router that makes LLM calls validates the optional X-LLM-Model-* / X-LLM-Thinking headers first (app/api/models.py).
llm = [Depends(models.apply_llm_overrides)]
app.include_router(models.router)
app.include_router(me.router)
app.include_router(my_data.router)
app.include_router(keys.router, dependencies=llm)
app.include_router(roadmaps.router, dependencies=llm)
app.include_router(jobs.router, dependencies=llm)
app.include_router(nodes.router, dependencies=llm)
app.include_router(projects.router, dependencies=llm)
app.include_router(subjects.router, dependencies=llm)
app.include_router(pack.router)                  # no model call: the learner's own chat writes


@app.get("/health", dependencies=[Depends(rate_limit("public"))])
async def health() -> dict[str, str | bool]:
    """Cheap liveness check, whether Projects and the subject form are switched on (the screens ask), and which code is running (git commit and a fingerprint of uncommitted edits, taken at startup).
    The frontend also calls it to wake the server on Render; the proof scripts compare the fingerprint with the files on disk."""
    return {"status": "ok", "auth": deps.auth_mode(settings), "projects": get_settings().projects_enabled,
            "subjects": get_settings().subjects_enabled, **started_version()}


@app.get("/health/db", dependencies=[Depends(rate_limit("public"))])
async def health_db() -> dict[str, bool]:
    """Checks the database connection and that the pgvector extension is enabled."""
    return await check_database()