"""
test_run_api_and_runner.py - POST /roadmaps/{id}/run, the run job's bookkeeping, and the startup sweep of interrupted jobs. All faked.
"""
import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps, roadmaps
from app.db import repo
from app.db.session import get_session
from app.ingestion.ledger import BudgetExceeded
from app.llm.gateway import LLMError
from app.pipeline import run_runner

KEY = "sk-secret-123"


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(roadmaps.router)
    state = type("S", (), {"modules": ["m"], "active": False, "created": [], "tasks": []})()

    class FakeSession:
        async def commit(self):
            pass

    async def fake_session():
        yield FakeSession()

    async def fake_user():
        return "user-1"

    async def module_ids(s, r, u):
        return state.modules

    async def has_active(s, r):
        return state.active

    async def create(s, r, u, kind="fill_gaps", job_id=None):
        state.created.append(kind)
        return uuid4()

    async def task(**kw):
        state.tasks.append(kw)

    app.dependency_overrides[get_session] = fake_session
    app.dependency_overrides[deps.current_user_id] = fake_user
    monkeypatch.setattr(roadmaps.repo, "module_ids", module_ids)
    monkeypatch.setattr(roadmaps.repo, "has_active_job", has_active)
    monkeypatch.setattr(roadmaps.repo, "create_fill_job", create)
    monkeypatch.setattr(roadmaps, "run_roadmap_job", task)
    return TestClient(app), state


def test_post_run_starts_one_job_for_a_planned_roadmap_and_never_returns_the_key(api):
    client, state = api
    r = client.post(f"/roadmaps/{uuid4()}/run", headers={"X-LLM-Key": KEY})
    assert r.status_code == 202 and KEY not in r.text and state.created == ["run_roadmap"] and state.tasks[0]["api_key"] == KEY


def test_post_run_rejects_unplanned_busy_and_keyless_requests(api):
    client, state = api
    rid = uuid4()
    assert client.post(f"/roadmaps/{rid}/run").status_code == 422
    assert client.post(f"/roadmaps/{rid}/run", headers={"X-LLM-Key": KEY, "X-LLM-Provider": "nope"}).status_code == 400
    state.modules = []
    assert client.post(f"/roadmaps/{rid}/run", headers={"X-LLM-Key": KEY}).status_code == 404
    state.modules, state.active = ["m"], True
    assert client.post(f"/roadmaps/{rid}/run", headers={"X-LLM-Key": KEY}).status_code == 409
    assert state.created == [] and state.tasks == []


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

    async def update_job(_s, *a, **kw):
        w.log.append(kw)

    async def set_status(_s, *a, **kw):
        w.log.append({"roadmap_status": a[1] if len(a) > 1 else None})
    monkeypatch.setattr(run_runner.repo, "update_job", update_job)
    monkeypatch.setattr(run_runner.repo, "set_roadmap_status", set_status)

    async def fake_run(deps, *, roadmap_id, user_id, on_stage, only_module=None):
        await on_stage("module 1/2: resolving")
        if isinstance(w.outcome, BaseException):
            raise w.outcome
        if callable(w.outcome):
            return await w.outcome()
        return w.outcome
    monkeypatch.setattr(run_runner, "run_roadmap", fake_run)
    w.run = lambda **kw: asyncio.run(run_runner.run_roadmap_job(job_id=uuid4(), roadmap_id=uuid4(), user_id="u", provider="gemini", api_key=KEY,
                                                                session_factory=factory, deps=object(), **kw))
    return w


def test_success_marks_the_job_done_and_restores_the_roadmap_status(world):
    world.outcome = {"modules": 2, "modules_done": 2}
    world.run()
    assert world.log[-2]["status"] == "done" and world.log[-2]["counts"]["modules_done"] == 2 and world.log[-1]["roadmap_status"] == "ready"
    assert any(e.get("stage") == "module 1/2: resolving" for e in world.log)


@pytest.mark.parametrize("error,kind", [
    (BudgetExceeded("supadata_credits", 90, 1, 90), "budget"),
    (LLMError("daily cap", "quota_exhausted"), "quota_exhausted"),
    (LookupError("no modules"), "not_planned"),
    (RuntimeError("secret detail"), "internal"),
])
def test_failures_are_recorded_with_a_kind_and_never_leak(world, error, kind):
    world.outcome = error
    world.run()
    failed = [e for e in world.log if e.get("status") in ("failed", "needs_key")][-1]
    assert failed["error"].startswith(kind + ":") and "secret detail" not in failed["error"] and KEY not in failed["error"]


def test_the_deadline_stops_the_run(world):
    async def slow():
        await asyncio.sleep(5)
    world.outcome = slow
    world.run(deadline_seconds=0.05)
    assert [e for e in world.log if e.get("status") == "failed"][-1]["error"].startswith("deadline:")


def test_the_startup_sweep_marks_unfinished_jobs_needs_key_and_says_how_to_continue():
    seen = {}

    class R:
        rowcount = 2

    class S:
        async def execute(self, statement, params):
            seen["sql"], seen["error"] = str(statement), params["e"]
            return R()

    assert asyncio.run(repo.interrupt_unfinished_jobs(S())) == 2
    assert "needs_key" in seen["sql"] and "'queued', 'running'" in seen["sql"] and seen["error"].startswith("interrupted:") and "same request" in seen["error"]


def test_a_module_id_makes_the_run_job_prepare_only_that_module(world, monkeypatch):
    seen = {}

    async def fake_run(deps, *, roadmap_id, user_id, on_stage, only_module=None):
        seen["only_module"] = only_module
        return {"modules_done": 1}
    monkeypatch.setattr(run_runner, "run_roadmap", fake_run)
    mid = uuid4()
    world.run(module_id=mid)
    assert seen["only_module"] == str(mid)
