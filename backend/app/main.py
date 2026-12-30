"""Configure the FastAPI application."""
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

# Log job stages and usage without keys.
_log = logging.getLogger("studygraph")
if not _log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s", "%H:%M:%S"))
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)

started_version()          # Record the version loaded at startup.

@asynccontextmanager
async def lifespan(_app: FastAPI):
    if deps.auth_mode(settings) == "dev-bypass":
        logging.getLogger("studygraph").warning("DEV BYPASS IS ON (APP_ENV=local, ALLOW_DEV_BYPASS=true): requests without a login token act as DEV_USER_ID. Never on a deployed server.")
    invited = len(settings.allowed_emails_set)                       # Log only the invite count, never the emails.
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

# Restrict browser requests to configured origins.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=False,  # Login tokens use headers, not cookies.
    allow_methods=["*"],
    allow_headers=["*"],
)

# Validate model override headers before LLM routes run.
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
app.include_router(pack.router)                  # The learner’s chat writes prompt pack answers.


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