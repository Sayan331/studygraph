"""
main.py - creates the FastAPI app: the entry point of the backend.

Why this file exists:
- Builds the `app` object that uvicorn runs.
- Sets CORS so only our frontend's address can call the API from a browser.
- Defines /health, which tells us (and later Render) that the server is alive.
Routers from app/api/ are attached here as they are written.
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.settings import get_settings

settings = get_settings()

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


@app.get("/health")
async def health() -> dict[str, str]:
    """Cheap liveness check. The frontend also calls it to wake the server on Render."""
    return {"status": "ok"}