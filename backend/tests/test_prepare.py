"""
test_prepare.py - "Prepare this module": the estimate shown before the button, and the endpoints.

The button shows the most credits the preparation can spend and what is left of the roadmap budget; nothing starts until it is pressed.
"""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import roadmaps
from app.db.session import get_session
from app.limits import get_limits
from app.pipeline.prepare import estimate_prepare
from tests.authkit import act_as_owner

LIM = get_limits()          # credits_per_roadmap 12, transcripts_per_roadmap 6, gap_fill.transcripts_per_run 2, cycle cap 90


def est(**kw):
    base = dict(steps=4, resolved=0, built=0, roadmap_credits_used=0, cycle_credits_used=0, limits=LIM)
    return estimate_prepare(**{**base, **kw})


def test_a_fresh_module_can_spend_resolve_plus_gap_fill_credits():
    e = est()
    assert e.max_credits == 8 and e.roadmap_credits_left == 12 and e.roadmap_credit_cap == 12 and not e.already_prepared


def test_the_roadmap_budget_limits_the_estimate():
    assert est(roadmap_credits_used=9).max_credits == 3
    assert est(roadmap_credits_used=12).max_credits == 0 and est(roadmap_credits_used=20).roadmap_credits_left == 0


def test_the_monthly_cycle_limits_the_estimate_too():
    e = est(cycle_credits_used=88)
    assert e.max_credits == 2 and e.cycle_credits_left == 2


def test_an_already_resolved_module_only_needs_gap_fill_credits():
    assert est(resolved=4).max_credits == 2


def test_a_built_module_is_reported_as_prepared_and_costs_nothing():
    e = est(resolved=4, built=4)
    assert e.already_prepared and e.max_credits == 0


def test_an_empty_module_is_not_prepared():
    assert not est(steps=0).already_prepared


# ---------------------------------------------------------------- endpoints

KEY = "sk-secret-123"
HEADERS = {"X-LLM-Key": KEY, "X-LLM-Provider": "gemini"}


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(roadmaps.router)

    class FakeSession:
        async def commit(self):
            pass

    async def fake_session():
        yield FakeSession()

    app.dependency_overrides[get_session] = fake_session
    act_as_owner(app, monkeypatch)
    st = type("S", (), {"exists": True, "active": False, "jobs": [], "tasks": [], "targets": [], "numbers": dict(steps=4, resolved=0, built=0, roadmap_credits_used=3, cycle_credits_used=12)})()

    async def not_prepared(session, **ids):
        return False

    async def module_exists(session, rid, uid, mid):
        return st.exists

    async def has_active_job(session, rid, **_):
        return st.active

    async def create_fill_job(session, rid, uid, kind, module_id=None):
        st.jobs.append(kind)
        st.targets.append(module_id)
        return uuid4()

    async def numbers(session, roadmap_id, module_id, user_id):
        return st.numbers

    async def task(**kw):
        st.tasks.append(kw)

    monkeypatch.setattr(roadmaps.repo, "module_exists", module_exists)
    monkeypatch.setattr(roadmaps.repo, "is_prepared_by_core", not_prepared)
    monkeypatch.setattr(roadmaps.repo, "has_active_job", has_active_job)
    monkeypatch.setattr(roadmaps.repo, "create_fill_job", create_fill_job)
    monkeypatch.setattr(roadmaps, "prepare_numbers", numbers)
    monkeypatch.setattr(roadmaps, "run_roadmap_job", task)
    return TestClient(app), st


def test_the_estimate_endpoint_reports_the_budget_and_starts_nothing(api):
    client, st = api
    mid = uuid4()
    r = client.get(f"/roadmaps/{uuid4()}/prepare_estimate", params={"module_id": str(mid)})
    assert r.status_code == 200
    body = r.json()
    assert body["max_credits"] == 8 and body["roadmap_credits_left"] == 9 and body["cycle_credits_left"] == 78 and body["roadmap_credit_cap"] == 12
    assert st.jobs == [] and st.tasks == []


def test_the_estimate_404s_for_a_module_that_is_not_in_the_roadmap(api):
    client, st = api
    st.exists = False
    assert client.get(f"/roadmaps/{uuid4()}/prepare_estimate", params={"module_id": str(uuid4())}).status_code == 404


def test_prepare_starts_a_single_module_run_job_with_the_key_never_echoed(api):
    client, st = api
    mid = uuid4()
    r = client.post(f"/roadmaps/{uuid4()}/prepare", json={"module_id": str(mid)}, headers=HEADERS)
    assert r.status_code == 202 and KEY not in r.text
    assert st.jobs == ["run_roadmap"] and st.targets == [st.tasks[0]["module_id"]]       # the job row says which module
    assert st.tasks[0]["module_id"] == mid and st.tasks[0]["api_key"] == KEY and st.tasks[0]["provider"] == "gemini"


def test_prepare_rejects_unknown_module_busy_roadmap_and_unknown_provider(api):
    client, st = api
    body = {"module_id": str(uuid4())}
    st.exists = False
    assert client.post(f"/roadmaps/{uuid4()}/prepare", json=body, headers=HEADERS).status_code == 404
    st.exists, st.active = True, True
    assert client.post(f"/roadmaps/{uuid4()}/prepare", json=body, headers=HEADERS).status_code == 409
    st.active = False
    assert client.post(f"/roadmaps/{uuid4()}/prepare", json=body, headers={**HEADERS, "X-LLM-Provider": "nope"}).status_code == 400
    assert client.post(f"/roadmaps/{uuid4()}/prepare", json=body).status_code == 422
    assert st.jobs == [] and st.tasks == []
