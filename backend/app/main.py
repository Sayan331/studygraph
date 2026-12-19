"""
main.py - creates the FastAPI app: the entry point of the backend.

Why this file exists:
- Builds the `app` object that uvicorn runs.
- Sets CORS so only our frontend's address can call the API from a browser.
- Defines /health (server alive) and /health/db (database reachable, pgvector on).
- Attaches the routers from app/api/.
"""
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import jobs, keys, nodes, roadmaps
from app.db.session import check_database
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

app = FastAPI(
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

app.include_router(keys.router)
app.include_router(roadmaps.router)
app.include_router(jobs.router)
app.include_router(nodes.router)


@app.get("/health")
async def health() -> dict[str, str | bool]:
    """Cheap liveness check, plus which code is running (git commit and a fingerprint of uncommitted edits, taken at startup).
    The frontend also calls it to wake the server on Render; the proof scripts compare the fingerprint with the files on disk."""
    return {"status": "ok", **started_version()}


@app.get("/health/db")
async def health_db() -> dict[str, bool]:
    """Checks the database connection and that the pgvector extension is enabled."""
    return await check_database()