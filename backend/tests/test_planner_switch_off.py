"""
test_planner_switch_off.py - with NEW_PLANNER off, the old planner asks the model exactly what it asked before and writes exactly the same.

How: a whole job runs with a fake model and a fake database; every request sent to the model and every database write is turned into one
fingerprint. The fingerprints below were taken from the code as it was BEFORE the area-by-area planner was wired in. If a change to the old
planner is wanted, update them in the same commit and say why.
"""
import hashlib
import json

import pytest

from app.llm import gateway
from tests.fakes_planner import FakeDB, FakeModel

# 27 Dec 2026: the fingerprints include the model names, and both Gemini names changed to exact versions (models.yaml), the strong one twice.
# With the earlier names put back, this code still gives the earlier fingerprints: only the names moved them.
FRESH = "c669bfece6266ba2"
STOPPED_THEN_RETRIED = "2811dc96840849e9"


def _fingerprint(model: FakeModel, db: FakeDB) -> str:
    requests = sorted(json.dumps(r, sort_keys=True) for r in model.requests)
    writes = [[name, args] for name, args in db.writes]
    for _name, args in writes:
        for arg in args:
            if isinstance(arg, dict) and isinstance(arg.get("counts"), dict):
                arg["counts"].pop("seconds", None)
    return hashlib.sha256(json.dumps([requests, writes], sort_keys=True).encode()).hexdigest()[:16]


@pytest.fixture
def world(monkeypatch):
    db, model = FakeDB(), FakeModel()
    db.install(monkeypatch, model, new_planner=False)
    token = gateway.llm_overrides.set(gateway.LLMOverrides(strong_model="gemini/gemini-3.6-flash"))
    try:
        yield db, model
    finally:
        gateway.llm_overrides.reset(token)


def test_a_fresh_job_sends_and_saves_what_it_always_did(world):
    db, model = world
    db.run()
    assert db.job["status"] == "done" and db.status == "ready" and db.plan == {}
    assert _fingerprint(model, db) == FRESH


def test_a_failed_job_and_its_retry_send_and_save_what_they_always_did(world):
    db, model = world
    model.script = lambda step, user: "quota_exhausted" if step == "old_details" and "<module>m2:" in user else None
    db.run()
    assert db.job["status"] == "failed" and db.partial is not None
    model.script = lambda _step, _user: None
    db.run(resume=True)
    assert db.job["status"] == "done" and db.plan == {}
    assert _fingerprint(model, db) == STOPPED_THEN_RETRIED


def test_a_bad_answer_gets_no_extra_tries_with_the_switch_off(world):
    db, model = world
    model.script = lambda step, _user: "wrong" if step == "profile" else None
    db.run()
    assert db.job["status"] == "failed" and len(model.calls("profile")) == 2      # the answer and its one repair, as before
