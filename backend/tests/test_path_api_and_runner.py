"""
test_path_api_and_runner.py - POST/GET /roadmaps/{id}/path and the build_path job's bookkeeping. All faked: no network, database or LLM.
"""
import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import roadmaps
from app.db.session import get_session
from app.ingestion.ledger import BudgetExceeded
from app.llm.gateway import LLMError
from app.pipeline import path_runner
from app.pipeline.path_builder import BuildError
from app.schemas.jobs import JobStatus
from app.schemas.path import PathSegment, PathStepView, PathView
from tests.authkit import act_as_owner
from tests.test_resolve_api_and_runner import FORBIDDEN, _field_names

KEY = "sk-secret-123"


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(roadmaps.router)
    state = type("S", (), {"committed": 0, "tasks": [], "module_ok": True, "active": False, "created": [], "path": None})()

    class FakeSession:
        async def commit(self):
            state.committed += 1

    async def fake_session():
        yield FakeSession()

    async def not_prepared(session, **ids):
        return False

    async def module_exists(session, rid, uid, mid):
        return state.module_ok

    async def has_active_job(session, rid, **_):
        return state.active

    async def create_build_job(session, rid, uid, module_id=None):
        assert module_id is not None            # the job row says which module
        job_id = uuid4()
        state.created.append(job_id)
        return job_id

    async def task(**kwargs):
        state.tasks.append(kwargs)

    async def load_path(session, rid, uid, module_id=None):
        state.asked = module_id
        return state.path

    app.dependency_overrides[get_session] = fake_session
    act_as_owner(app, monkeypatch)
    monkeypatch.setattr(roadmaps.repo, "module_exists", module_exists)
    monkeypatch.setattr(roadmaps.repo, "is_prepared_by_core", not_prepared)
    monkeypatch.setattr(roadmaps.repo, "has_active_job", has_active_job)
    monkeypatch.setattr(roadmaps.repo, "create_build_job", create_build_job)
    monkeypatch.setattr(roadmaps, "run_build_path_job", task)
    monkeypatch.setattr(roadmaps.path_repo, "load_path", load_path)
    return TestClient(app), state


def test_post_path_starts_a_job_and_never_returns_the_key(api):
    client, state = api
    rid, mid = uuid4(), uuid4()
    r = client.post(f"/roadmaps/{rid}/path", json={"module_id": str(mid)}, headers={"X-LLM-Key": KEY})
    assert r.status_code == 202 and set(r.json()) == {"roadmap_id", "job_id"} and KEY not in r.text
    assert state.tasks[0]["module_id"] == mid and state.tasks[0]["api_key"] == KEY and state.committed == 1


def test_post_path_rejects_bad_requests_before_creating_anything(api):
    client, state = api
    rid, body = uuid4(), {"module_id": str(uuid4())}
    assert client.post(f"/roadmaps/{rid}/path", json=body).status_code == 422
    assert client.post(f"/roadmaps/{rid}/path", json=body, headers={"X-LLM-Key": KEY, "X-LLM-Provider": "nope"}).status_code == 400
    state.module_ok = False
    assert client.post(f"/roadmaps/{rid}/path", json=body, headers={"X-LLM-Key": KEY}).status_code == 404
    state.module_ok, state.active = True, True
    assert client.post(f"/roadmaps/{rid}/path", json=body, headers={"X-LLM-Key": KEY}).status_code == 409
    assert state.created == [] and state.tasks == []


def test_get_path_returns_steps_with_segments_gaps_and_vetoes(api):
    client, state = api
    seg = PathSegment(youtube_id="v1", start_s=76, end_s=240, score=0.82, coverage=2.5, depth="intro", clarity=3.0, summary="Explains tokens.",
                      ref="v1:76-240", role="primary")
    state.path = PathView(roadmap_id=uuid4(), steps=[PathStepView(
        position=1, concept_slug="tokens", concept_title="Tokens", module_id=uuid4(), level="foundation", est_minutes=20, gap=False, built=True,
        why_next="Start here.", segments=[seg], vetoed_segments=[seg.model_copy(update={"veto_reason": "off topic"})])])
    mid = uuid4()
    body = client.get(f"/roadmaps/{state.path.roadmap_id}/path", params={"module_id": str(mid)}).json()
    assert body["steps"][0]["segments"][0]["ref"] == "v1:76-240" and body["steps"][0]["vetoed_segments"][0]["veto_reason"] == "off topic"
    assert state.asked == mid
    state.path = None
    assert client.get(f"/roadmaps/{uuid4()}/path").status_code == 404


@pytest.mark.parametrize("model", [PathView, PathSegment])
def test_path_responses_have_no_field_that_could_carry_transcript_text(model):
    assert not (_field_names(model.model_json_schema()) & FORBIDDEN)


# ---------------------------------------------------------------- runner

@pytest.fixture
def world(monkeypatch):
    w = type("W", (), {})()
    w.log, w.outcome = [], None

    @asynccontextmanager
    async def factory():
        class S:
            @asynccontextmanager
            async def begin(self_inner):
                yield
        yield S()

    async def update_job(_s, *args, **kwargs):
        w.log.append(kwargs)
    monkeypatch.setattr(path_runner.repo, "update_job", update_job)

    async def fake_build(deps, *, roadmap_id, user_id, module_id, on_stage):
        await on_stage("choosing")
        if isinstance(w.outcome, BaseException):
            raise w.outcome
        if callable(w.outcome):
            return await w.outcome()
        return w.outcome
    monkeypatch.setattr(path_runner, "build_path", fake_build)
    w.run = lambda **kw: asyncio.run(path_runner.run_build_path_job(
        job_id=uuid4(), roadmap_id=uuid4(), user_id="u", module_id=uuid4(), provider="gemini", api_key=KEY, session_factory=factory,
        deps=object(), **kw))
    return w


def test_success_marks_the_job_done_with_counts(world):
    world.outcome = {"steps": 4, "educator_vetoes": 1}
    world.run()
    assert world.log[0]["status"] == "running" and world.log[1]["stage"] == "choosing"
    assert world.log[-1]["status"] == "done" and world.log[-1]["counts"]["educator_vetoes"] == 1 and "llm_calls" in world.log[-1]["counts"]


@pytest.mark.parametrize("error,kind", [
    (BuildError("resolve first", "not_resolved"), "not_resolved"),
    (BudgetExceeded("llm_educator_calls", 0, 1, 0), "budget"),
    (LLMError("daily cap", "quota_exhausted"), "quota_exhausted"),
    (RuntimeError("secret detail"), "internal"),
])
def test_failures_are_written_to_the_job_with_a_kind(world, error, kind):
    world.outcome = error
    world.run()
    last = world.log[-1]
    assert last["status"] == "failed" and last["error"].startswith(kind + ":") and "secret detail" not in last["error"] and KEY not in last["error"]


def test_auth_failure_asks_for_a_new_key_and_the_deadline_stops_the_job(world):
    world.outcome = LLMError("bad key", "auth")
    world.run()
    assert world.log[-1]["status"] == "needs_key"

    async def slow():
        await asyncio.sleep(5)
    world.outcome = slow
    world.run(deadline_seconds=0.05)
    assert world.log[-1]["error"].startswith("deadline:")


def test_job_status_accepts_the_new_kind():
    assert "build_path" in JobStatus.model_json_schema()["properties"]["kind"]["enum"]


def test_the_path_step_reports_watch_minutes_in_its_schema():
    assert "watch_minutes" in PathStepView.model_json_schema()["properties"]
