"""
test_api.py - the HTTP layer with fakes (no network, no database, no LLM).

Checks: POST /roadmaps answers 202 with ids and hands the key to the background task but never echoes
it; unknown provider and missing key are rejected before any row is created; GET routes return 404 for
unknown ids and the repo's data otherwise.
"""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps, jobs, roadmaps
from app.db.session import get_session
from app.schemas.jobs import JobStatus
from app.schemas.roadmaps import RoadmapView

KEY = "sk-secret-123"


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(roadmaps.router)
    app.include_router(jobs.router)

    class FakeSession:
        @asynccontextmanager
        async def begin(self):
            yield

    async def fake_session():
        yield FakeSession()

    async def fake_user():
        return "user-1"

    app.dependency_overrides[get_session] = fake_session
    app.dependency_overrides[deps.current_user_id] = fake_user
    state = type("S", (), {"created": [], "tasks": [], "roadmap": None, "job": None})()

    async def create(session, user_id, intake):
        ids = (uuid4(), uuid4())
        state.created.append((user_id, intake.topics))
        return ids

    async def task(**kwargs):
        state.tasks.append(kwargs)

    async def load_roadmap(session, rid, uid):
        return state.roadmap

    async def get_job(session, jid, uid):
        return state.job

    monkeypatch.setattr(roadmaps.repo, "create_roadmap_and_job", create)
    monkeypatch.setattr(roadmaps, "run_generate_job", task)
    monkeypatch.setattr(roadmaps.repo, "load_roadmap", load_roadmap)
    monkeypatch.setattr(jobs.repo, "get_job", get_job)
    return TestClient(app), state


def test_post_starts_job_and_never_returns_the_key(api):
    client, state = api
    r = client.post("/roadmaps", json={"topics": ["RAG"]}, headers={"X-LLM-Key": KEY, "X-LLM-Provider": "Gemini"})
    assert r.status_code == 202
    body = r.json()
    assert set(body) == {"roadmap_id", "job_id"} and KEY not in r.text
    assert state.created == [("user-1", ["RAG"])]
    task = state.tasks[0]
    assert task["api_key"] == KEY and task["provider"] == "gemini"          # lower-cased
    assert str(task["job_id"]) == body["job_id"] and task["user_id"] == "user-1"


def test_bad_requests_create_nothing(api):
    client, state = api
    assert client.post("/roadmaps", json={"topics": ["RAG"]}).status_code == 422                  # no key header
    assert client.post("/roadmaps", json={"topics": ["RAG"]},
                       headers={"X-LLM-Key": KEY, "X-LLM-Provider": "nope"}).status_code == 400
    r = client.post("/roadmaps", json={"topics": []}, headers={"X-LLM-Key": KEY})                 # empty topics
    assert r.status_code == 422 and KEY not in r.text
    assert state.created == [] and state.tasks == []


def test_get_job_and_roadmap_404_then_data(api):
    client, state = api
    assert client.get(f"/jobs/{uuid4()}").status_code == 404
    assert client.get(f"/roadmaps/{uuid4()}").status_code == 404
    assert client.get("/jobs/not-a-uuid").status_code == 422

    now = datetime.now(timezone.utc)
    state.job = JobStatus(id=uuid4(), roadmap_id=uuid4(), kind="generate", status="failed", stage="architect",
                          counts={"concepts": 3}, error="stopped", error_kind="deadline", created_at=now, updated_at=now)
    body = client.get(f"/jobs/{state.job.id}").json()
    assert (body["status"], body["stage"], body["error_kind"], body["counts"]) == ("failed", "architect", "deadline", {"concepts": 3})

    state.roadmap = RoadmapView(id=uuid4(), title="RAG", topics=["RAG"], status="ready", learner_profile=None,
                                modules=[], concepts=[], edges=[], study_order=["a", "b"])
    assert client.get(f"/roadmaps/{state.roadmap.id}").json()["study_order"] == ["a", "b"]
