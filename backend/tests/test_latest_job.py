"""
test_latest_job.py - a module job records what it works on, and the roadmap can report its newest job.
The real SQL is checked against the database by `python -m scripts.smoke_progress_db`.
"""
import asyncio
import json
from datetime import datetime, timezone
from uuid import uuid4

from app.db import repo

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


class Result:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row


class Session:
    def __init__(self, row=None):
        self.row, self.calls = row, []

    async def execute(self, statement, params=None):
        self.calls.append((str(statement), params or {}))
        return Result(self.row)


def test_a_module_job_is_created_knowing_its_module_and_concept():
    module, concept = uuid4(), uuid4()
    session = Session()
    asyncio.run(repo.create_fill_job(session, uuid4(), "user", kind="regenerate_node", module_id=module, concept_id=concept))
    assert json.loads(session.calls[0][1]["counts"]) == {"module_id": str(module), "concept_id": str(concept)}


def test_a_job_without_a_module_starts_with_empty_counts():
    session = Session()
    asyncio.run(repo.create_fill_job(session, uuid4(), "user", kind="run_roadmap"))
    assert json.loads(session.calls[0][1]["counts"]) == {}


def test_finishing_a_job_keeps_what_it_was_for():
    session = Session()
    asyncio.run(repo.update_job(session, uuid4(), status="done", counts={"gaps": 1}))
    assert "'module_id'" in session.calls[0][0] and "'concept_id'" in session.calls[0][0]


def test_the_newest_job_is_read_for_this_user_and_roadmap_only():
    job, module = uuid4(), uuid4()
    session = Session({"id": job, "kind": "run_roadmap", "status": "running", "module_id": str(module), "concept_id": None, "updated_at": NOW})
    roadmap = uuid4()
    latest = asyncio.run(repo.latest_job(session, roadmap, "user"))
    assert (latest.id, latest.status, latest.module_id) == (job, "running", module)
    sql, params = session.calls[0]
    assert "user_id = cast(:uid as uuid)" in sql and params == {"rid": str(roadmap), "uid": "user"}
    assert asyncio.run(repo.latest_job(Session(None), roadmap, "user")) is None
