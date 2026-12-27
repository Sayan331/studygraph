"""
test_resolve_api_and_runner.py - POST /roadmaps/{id}/resolve, the resolve job's bookkeeping, and the rule that
transcript text never leaves the server. All faked: no network, no database, no LLM.
"""
import asyncio
import re
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import jobs, roadmaps
from app.db.session import get_session
from app.ingestion.ledger import BudgetExceeded
from app.llm.gateway import LLMError
from app.pipeline import resolve_runner
from app.pipeline.resolver import ResolveError
from app.schemas.jobs import JobStatus
from app.schemas.mapping import Segment
from app.schemas.roadmaps import RoadmapView
from tests.authkit import act_as_owner

KEY = "sk-secret-123"


# ---------------------------------------------------------------- API

@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(roadmaps.router)
    state = type("S", (), {"committed": 0, "tasks": [], "module_ok": True, "active": False, "created": []})()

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

    async def create_resolve_job(session, rid, uid, module_id=None):
        assert module_id is not None            # the job row says which module
        job_id = uuid4()
        state.created.append(job_id)
        return job_id

    async def task(**kwargs):
        state.tasks.append(kwargs)

    app.dependency_overrides[get_session] = fake_session
    act_as_owner(app, monkeypatch)
    monkeypatch.setattr(roadmaps.repo, "module_exists", module_exists)
    monkeypatch.setattr(roadmaps.repo, "is_prepared_by_core", not_prepared)
    monkeypatch.setattr(roadmaps.repo, "has_active_job", has_active_job)
    monkeypatch.setattr(roadmaps.repo, "create_resolve_job", create_resolve_job)
    monkeypatch.setattr(roadmaps, "run_resolve_job", task)
    return TestClient(app), state


def test_resolve_starts_a_job_and_never_returns_the_key(api):
    client, state = api
    rid, mid = uuid4(), uuid4()
    r = client.post(f"/roadmaps/{rid}/resolve", json={"module_id": str(mid)}, headers={"X-LLM-Key": KEY})
    assert r.status_code == 202 and set(r.json()) == {"roadmap_id", "job_id"} and KEY not in r.text
    task = state.tasks[0]
    assert task["module_id"] == mid and task["api_key"] == KEY and task["provider"] == "gemini" and state.committed == 1


def test_resolve_rejects_bad_requests_before_creating_anything(api):
    client, state = api
    rid, body = uuid4(), {"module_id": str(uuid4())}
    assert client.post(f"/roadmaps/{rid}/resolve", json=body).status_code == 422                       # no key header
    assert client.post(f"/roadmaps/{rid}/resolve", json={}, headers={"X-LLM-Key": KEY}).status_code == 422
    assert client.post(f"/roadmaps/{rid}/resolve", json=body, headers={"X-LLM-Key": KEY, "X-LLM-Provider": "nope"}).status_code == 400
    state.module_ok = False
    assert client.post(f"/roadmaps/{rid}/resolve", json=body, headers={"X-LLM-Key": KEY}).status_code == 404
    state.module_ok, state.active = True, True
    assert client.post(f"/roadmaps/{rid}/resolve", json=body, headers={"X-LLM-Key": KEY}).status_code == 409
    assert state.created == [] and state.tasks == []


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

    def recorder(name):
        async def fn(_s, *args, **kwargs):
            w.log.append((name, args, kwargs))
        return fn

    for name in ("update_job", "set_roadmap_status"):
        monkeypatch.setattr(resolve_runner.repo, name, recorder(name))

    async def fake_resolve(deps, *, roadmap_id, user_id, module_id, on_stage):
        await on_stage("scouting")
        if isinstance(w.outcome, BaseException):
            raise w.outcome
        if callable(w.outcome):
            return await w.outcome()
        return w.outcome

    monkeypatch.setattr(resolve_runner, "resolve_module", fake_resolve)

    def run(**kw):
        asyncio.run(resolve_runner.run_resolve_job(job_id=uuid4(), roadmap_id=uuid4(), user_id="u", module_id=uuid4(), provider="gemini",
                                                   api_key=KEY, session_factory=factory, deps=object(), **kw))
    w.run = run
    w.job_updates = lambda: [k for n, _, k in w.log if n == "update_job"]
    w.roadmap_statuses = lambda: [a[1] for n, a, _ in w.log if n == "set_roadmap_status"]
    return w


def test_success_marks_the_job_done_with_counts_and_restores_the_roadmap_status(world):
    world.outcome = {"transcripts_fetched": 2, "concepts_mapped": 5}
    world.run()
    updates = world.job_updates()
    assert updates[0]["status"] == "running" and updates[1]["stage"] == "scouting"
    assert updates[-1]["status"] == "done" and updates[-1]["counts"]["transcripts_fetched"] == 2 and "llm_calls" in updates[-1]["counts"]
    assert world.roadmap_statuses() == ["resolving", "ready"]


@pytest.mark.parametrize("error,kind", [
    (ResolveError("not_found", "no such module"), "not_found"),
    (BudgetExceeded("supadata_credits", 90, 1, 90), "budget"),
    (LLMError("daily cap", "quota_exhausted"), "quota_exhausted"),
    (RuntimeError("secret detail"), "internal"),
])
def test_failures_are_written_to_the_job_with_a_kind_and_the_roadmap_is_restored(world, error, kind):
    world.outcome = error
    world.run()
    last = world.job_updates()[-1]
    assert last["status"] == "failed" and last["error"].startswith(kind + ":")
    assert "secret detail" not in last["error"] and KEY not in last["error"]
    assert world.roadmap_statuses()[-1] == "ready"


def test_auth_failures_ask_for_a_new_key(world):
    world.outcome = LLMError("bad key", "auth")
    world.run()
    assert world.job_updates()[-1]["status"] == "needs_key"


def test_the_deadline_stops_the_job_with_kind_deadline(world):
    async def slow():
        await asyncio.sleep(5)
    world.outcome = slow
    world.run(deadline_seconds=0.05)
    last = world.job_updates()[-1]
    assert last["status"] == "failed" and last["error"].startswith("deadline:")


# ---------------------------------------------------------------- transcript text stays on the server

def _field_names(schema: dict, seen: set | None = None) -> set[str]:
    names, seen = set(), seen or set()
    defs = schema.get("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.get("properties", {}).items():
                names.add(key)
                walk(value)
            if "$ref" in node and node["$ref"] not in seen:
                seen.add(node["$ref"])
                walk(defs.get(node["$ref"].split("/")[-1], {}))
            for key in ("items", "anyOf", "allOf", "oneOf", "additionalProperties"):
                walk(node.get(key))
        elif isinstance(node, list):
            for item in node:
                walk(item)
    walk(schema)
    return names


FORBIDDEN = {"text", "transcript", "raw_segments", "chunks", "quote", "content"}


@pytest.mark.parametrize("model", [RoadmapView, JobStatus, Segment])
def test_no_response_model_has_a_field_that_could_carry_transcript_text(model):
    assert not (_field_names(model.model_json_schema()) & FORBIDDEN)


def test_api_code_never_reads_transcript_tables_or_the_retrieval_function():
    api_dir = Path(roadmaps.__file__).parent
    pattern = re.compile(r"transcript_chunks|raw_segments|top_chunks|resources_repo|fetch\(")
    offenders = [p.name for p in api_dir.glob("*.py") if pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []
