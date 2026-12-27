"""
test_fill_api_and_runner.py - POST /roadmaps/{id}/fill_gaps, POST /nodes/{id}/regenerate and the fill_gaps job's bookkeeping. All faked.
"""
import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import nodes, roadmaps
from app.db.session import get_session
from app.ingestion.ledger import BudgetExceeded
from app.llm.gateway import LLMError
from app.pipeline import fill_runner
from app.pipeline.resolver import ResolveError
from app.schemas.jobs import JobStatus
from tests.authkit import act_as_owner

KEY = "sk-secret-123"


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(roadmaps.router)
    app.include_router(nodes.router)
    state = type("S", (), {"committed": 0, "tasks": [], "module_ok": True, "active": False, "created": [], "targets": [], "where": None})()

    class FakeSession:
        async def commit(self):
            state.committed += 1

    async def fake_session():
        yield FakeSession()

    async def create(session, rid, uid, kind="fill_gaps", job_id=None, module_id=None, concept_id=None):
        state.created.append(kind)
        state.targets.append((module_id, concept_id))
        return uuid4()

    async def task(**kwargs):
        state.tasks.append(kwargs)

    app.dependency_overrides[get_session] = fake_session
    act_as_owner(app, monkeypatch)
    for module in (roadmaps, nodes):
        monkeypatch.setattr(module.repo, "has_active_job", lambda s, r, **_: _async(state.active))
        monkeypatch.setattr(module.repo, "create_fill_job", create)
    monkeypatch.setattr(roadmaps.repo, "module_exists", lambda s, r, u, m: _async(state.module_ok))
    monkeypatch.setattr(roadmaps.repo, "is_prepared_by_core", lambda s, **ids: _async(False))
    monkeypatch.setattr(nodes.repo, "concept_location", lambda s, c, u: _async(state.where))
    monkeypatch.setattr(nodes.repo, "roadmap_of_concept", lambda s, c: _async(uuid4()))          # which roadmap the concept is in (access is faked by act_as_owner)
    monkeypatch.setattr(roadmaps, "run_fill_job", task)
    monkeypatch.setattr(nodes, "run_fill_job", task)
    return TestClient(app), state


async def _async(value):
    return value


def test_post_fill_gaps_starts_a_job_and_never_returns_the_key(api):
    client, state = api
    rid, mid = uuid4(), uuid4()
    r = client.post(f"/roadmaps/{rid}/fill_gaps", json={"module_id": str(mid)}, headers={"X-LLM-Key": KEY})
    assert r.status_code == 202 and set(r.json()) == {"roadmap_id", "job_id"} and KEY not in r.text
    assert state.created == ["fill_gaps"] and state.tasks[0]["module_id"] == mid and state.tasks[0].get("refill") is None


def test_fill_gaps_rejects_bad_requests_before_creating_anything(api):
    client, state = api
    rid, body = uuid4(), {"module_id": str(uuid4())}
    assert client.post(f"/roadmaps/{rid}/fill_gaps", json=body).status_code == 422
    assert client.post(f"/roadmaps/{rid}/fill_gaps", json=body, headers={"X-LLM-Key": KEY, "X-LLM-Provider": "nope"}).status_code == 400
    state.module_ok = False
    assert client.post(f"/roadmaps/{rid}/fill_gaps", json=body, headers={"X-LLM-Key": KEY}).status_code == 404
    state.module_ok, state.active = True, True
    assert client.post(f"/roadmaps/{rid}/fill_gaps", json=body, headers={"X-LLM-Key": KEY}).status_code == 409
    assert state.created == [] and state.tasks == []


def test_regenerate_runs_the_fill_job_for_that_one_concept_with_refill(api):
    client, state = api
    cid, rid, mid = uuid4(), uuid4(), uuid4()
    state.where = (rid, mid, False)
    r = client.post(f"/nodes/{cid}/regenerate", headers={"X-LLM-Key": KEY})
    assert r.status_code == 202 and KEY not in r.text and state.created == ["regenerate_node"]
    assert state.targets == [(mid, cid)]                              # the job row says which module and concept
    assert state.tasks[0]["only_concept_ids"] == {str(cid)} and state.tasks[0]["refill"] is True and state.tasks[0]["module_id"] == mid


def test_regenerate_refuses_unknown_concepts_concepts_with_a_video_and_busy_roadmaps(api):
    client, state = api
    cid = uuid4()
    assert client.post(f"/nodes/{cid}/regenerate", headers={"X-LLM-Key": KEY}).status_code == 404
    assert client.post(f"/nodes/{cid}/regenerate").status_code == 422
    state.where = (uuid4(), uuid4(), True)
    assert client.post(f"/nodes/{cid}/regenerate", headers={"X-LLM-Key": KEY}).status_code == 409
    state.where = (uuid4(), uuid4(), False)
    state.active = True
    assert client.post(f"/nodes/{cid}/regenerate", headers={"X-LLM-Key": KEY}).status_code == 409
    assert state.created == [] and state.tasks == []


# ---------------------------------------------------------------- runner

@pytest.fixture
def world(monkeypatch):
    w = type("W", (), {})()
    w.log, w.outcome, w.order, w.shown = [], None, [], []

    @asynccontextmanager
    async def factory():
        class S:
            @asynccontextmanager
            async def begin(self_inner):
                yield
        yield S()

    async def update_job(_s, *args, **kwargs):
        w.log.append(kwargs)
        w.order.append(kwargs.get("status"))
    monkeypatch.setattr(fill_runner.repo, "update_job", update_job)

    async def gap_concept_ids(_s, rid, mid, include_filled=False):
        return {"gap-1", "gap-2"}
    monkeypatch.setattr(fill_runner.repo, "gap_concept_ids", gap_concept_ids)

    async def show_found(_s, rid, concept_ids):
        w.shown.append(set(concept_ids))
        w.order.append("shown")
    monkeypatch.setattr(fill_runner.path_repo, "show_found", show_found)

    async def fake_fill(deps, *, roadmap_id, user_id, module_id, refill, only_concept_ids, video_only, on_stage):
        w.args = (refill, only_concept_ids)
        await on_stage("library")
        if isinstance(w.outcome, BaseException):
            raise w.outcome
        if callable(w.outcome):
            return await w.outcome()
        return w.outcome
    monkeypatch.setattr(fill_runner, "fill_gaps", fake_fill)
    w.run = lambda **kw: asyncio.run(fill_runner.run_fill_job(
        job_id=uuid4(), roadmap_id=uuid4(), user_id="u", module_id=uuid4(), provider="gemini", api_key=KEY, session_factory=factory,
        deps=object(), **kw))
    return w


def test_success_marks_the_job_done_and_keeps_the_outcomes(world):
    world.outcome = {"gaps": 2, "outcomes": {"a": "article", "b": "note"}}
    world.run(refill=True, only_concept_ids={"x"})
    assert world.args == (True, {"x"}) and world.log[0]["status"] == "running" and world.log[1]["stage"] == "library"
    assert world.log[-1]["status"] == "done" and world.log[-1]["counts"]["outcomes"] == {"a": "article", "b": "note"} and "llm_calls" in world.log[-1]["counts"]


@pytest.mark.parametrize("error,kind", [
    (ResolveError("not_found", "no module"), "not_found"),
    (BudgetExceeded("youtube_searches", 30, 1, 30), "budget"),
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


def test_what_was_found_is_shown_before_the_job_says_done(world):
    """The screens read another column than the one the search writes, so the job must copy the result across."""
    world.outcome = {"gaps": 1, "outcomes": {"a": "article"}}
    world.run(refill=True, only_concept_ids={"x"})
    assert world.shown == [{"x"}] and world.order.index("shown") < world.order.index("done")
    world.run()                                                       # the module job: its gap concepts
    assert world.shown[-1] == {"gap-1", "gap-2"}


def test_a_job_that_stops_half_way_still_shows_what_it_saved(world):
    world.outcome = LLMError("daily cap", "quota_exhausted")
    world.run()
    assert world.shown == [{"gap-1", "gap-2"}] and world.log[-1]["status"] == "failed" and world.log[-1]["error"].startswith("quota_exhausted:")


def test_job_status_accepts_the_new_kinds_and_outcome_counts():
    kinds = JobStatus.model_json_schema()["properties"]["kind"]["enum"]
    assert {"fill_gaps", "run_roadmap", "regenerate_node"} <= set(kinds)
    from datetime import datetime
    JobStatus(id=uuid4(), roadmap_id=uuid4(), kind="fill_gaps", status="done", counts={"gaps": 1, "outcomes": {"a": "note"}}, created_at=datetime.now(), updated_at=datetime.now())
