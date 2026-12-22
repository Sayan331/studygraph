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

from app.api import jobs, roadmaps
from app.db.session import get_session
from app.schemas.jobs import JobStatus
from app.schemas.roadmaps import RoadmapView
from tests.authkit import act_as_owner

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

    app.dependency_overrides[get_session] = fake_session
    act_as_owner(app, monkeypatch)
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


# ---------------------------------------------------------------- POST /jobs/{id}/retry

@pytest.fixture
def retry_api(monkeypatch):
    from app.db.repo import ResumeState
    from app.schemas.profile import Intake

    app = FastAPI()
    app.include_router(jobs.router)
    state = type("S", (), {})()
    state.committed, state.tasks, state.new_status = 0, [], []
    state.roadmap_id = uuid4()
    now = datetime.now(timezone.utc)
    state.job = JobStatus(id=uuid4(), roadmap_id=state.roadmap_id, kind="generate", status="failed", stage="architect",
                          counts={}, error="boom", error_kind="deadline", created_at=now, updated_at=now)
    state.saved = ResumeState(intake=Intake(topics=["RAG"]), profile=None, progress=None)
    state.active = False
    state.has_work = False

    class FakeSession:
        async def commit(self):
            state.committed += 1

    async def fake_session():
        yield FakeSession()

    async def get_job(session, jid, uid):
        return state.job

    async def load_state(session, rid, uid):
        return state.saved

    async def has_active(session, rid):
        return state.active

    async def create_job(session, rid, uid, job_id=None):
        state.new_job = uuid4()
        return state.new_job

    async def set_status(session, rid, status):
        state.new_status.append(status)

    async def has_work(session, rid):
        return state.has_work

    async def task(**kwargs):
        state.tasks.append(kwargs)

    app.dependency_overrides[get_session] = fake_session
    act_as_owner(app, monkeypatch)
    for name, fn in (("get_job", get_job), ("load_resume_state", load_state), ("has_active_job", has_active),
                     ("create_job", create_job), ("set_roadmap_status", set_status), ("has_saved_work", has_work)):
        monkeypatch.setattr(jobs.repo, name, fn)
    monkeypatch.setattr(jobs, "run_generate_job", task)
    return TestClient(app), state


def _retry(client, **headers):
    return client.post(f"/jobs/{uuid4()}/retry", headers={"X-LLM-Key": KEY, **headers})


def test_retry_starts_a_resuming_job_with_the_key_in_memory_only(retry_api):
    client, state = retry_api
    r = _retry(client)
    assert r.status_code == 202 and KEY not in r.text
    assert r.json() == {"roadmap_id": str(state.roadmap_id), "job_id": str(state.new_job)}
    task = state.tasks[0]
    assert task["resume"] is True and task["api_key"] == KEY and task["job_id"] == state.new_job
    assert "intake" not in task                                   # the runner reads it from the database
    assert state.new_status == ["planning"] and state.committed == 1


def test_retry_is_refused_when_it_would_be_wrong(retry_api):
    client, state = retry_api
    assert client.post(f"/jobs/{uuid4()}/retry").status_code == 422                       # no key header
    assert _retry(client, **{"X-LLM-Provider": "nope"}).status_code == 400
    state.job = state.job.model_copy(update={"status": "running"})
    assert _retry(client).status_code == 409                                              # only failed jobs
    state.job = state.job.model_copy(update={"status": "done"})
    assert _retry(client).status_code == 409
    state.job = state.job.model_copy(update={"status": "needs_key"})                     # a wrong key can be fixed
    state.active = True
    assert _retry(client).status_code == 409                                              # another job is running
    state.active = False
    state.saved = state.saved.__class__(intake=None, profile=None, progress=None)
    assert _retry(client).status_code == 409                                              # old roadmap: no intake saved
    assert state.tasks == [] and state.committed == 0


@pytest.mark.parametrize("kind", ["run_roadmap", "resolve_module", "regenerate_node", "build_path", "fill_gaps"])
@pytest.mark.parametrize("status", ["failed", "needs_key"])
def test_retry_refuses_every_job_that_is_not_planning(retry_api, kind, status):
    """A failed "Prepare this module" (run_roadmap) used to be retried as planning, which replaces every concept of the roadmap."""
    client, state = retry_api
    state.job = state.job.model_copy(update={"kind": kind, "status": status})
    r = _retry(client)
    assert r.status_code == 409 and "Prepare this module" in r.json()["detail"]
    assert state.tasks == [] and state.committed == 0 and state.new_status == []


def test_retry_of_planning_is_refused_when_the_roadmap_has_prepared_work(retry_api):
    client, state = retry_api
    state.has_work = True                                       # a partly planned roadmap whose modules were prepared afterwards
    r = _retry(client)
    assert r.status_code == 409 and "would delete them" in r.json()["detail"]
    assert state.tasks == [] and state.committed == 0 and state.new_status == []


def test_retry_unknown_job_is_404(retry_api):
    client, state = retry_api
    state.job = None
    assert _retry(client).status_code == 404
