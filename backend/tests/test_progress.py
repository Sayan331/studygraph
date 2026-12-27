"""
test_progress.py -: per-learner progress and the "My roadmaps" list, with fakes (no network, no database).

Checks:
- percent_of / summarize: rounded DOWN (never 100% early), 0 for an empty roadmap, repeated ids counted once.
- progress_repo SQL: the ownership check runs first and carries the user id; ticking writes status 'done', unticking 'not_started' (the row is
  kept, so its timestamp says when it changed); the upsert targets the table's primary key, so repeating a request is harmless.
- list_roadmaps turns rows into items and computes the percentage in Python.
- HTTP: PUT answers 200 with the new totals and commits; 404 when the concept is not in the learner's roadmap; 422 for a bad body;
  GET /roadmaps lists only what the repo returns for the current user; RoadmapView and PathView carry progress.
The real SQL is proven against the database (inside a rolled-back transaction) by `python -m scripts.smoke_progress_db`.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps, roadmaps
from app.db import progress_repo
from app.db.session import get_session
from app.schemas.path import PathView
from app.schemas.progress import ProgressSaved, ProgressSummary, RoadmapListItem, percent_of, summarize
from app.schemas.roadmaps import RoadmapView

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- pure maths

def test_percent_rounds_down_and_never_reaches_100_early():
    assert percent_of(0, 0) == 0                      # an empty or failed roadmap
    assert percent_of(1, 3) == 33
    assert percent_of(2, 3) == 66
    assert percent_of(199, 200) == 99                 # 99.5% must not show as 100
    assert percent_of(3, 3) == 100
    assert percent_of(5, 3) == 100 and percent_of(-1, 3) == 0   # nonsense input stays inside 0..100


def test_summarize_counts_each_concept_once():
    a, b = uuid4(), uuid4()
    s = summarize(4, [a, b, a])
    assert (s.done, s.total, s.percent) == (2, 4, 50)
    assert set(s.done_concept_ids) == {a, b}
    assert summarize(0, []).percent == 0


# ---------------------------------------------------------------- repo SQL, recorded

class Rows:
    def __init__(self, rows):
        self.rows = rows

    def first(self):
        return self.rows[0] if self.rows else None

    def scalar(self):
        if not self.rows:
            return None
        row = self.rows[0]
        return row[0] if isinstance(row, tuple) else row                # like SQLAlchemy: the first column of the first row

    def all(self):
        return self.rows

    def mappings(self):
        return self


class RecordingSession:
    """Answers each execute() with the next scripted result and remembers (sql, params)."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        self.calls.append((" ".join(str(statement).split()), params or {}))
        return Rows(self.results.pop(0) if self.results else [])


def test_set_done_checks_ownership_first_and_stops_when_not_found():
    s = RecordingSession([])                                              # the ownership query finds nothing
    saved = asyncio.run(progress_repo.set_done(s, uuid4(), uuid4(), "user-1", True))
    assert saved is None
    assert len(s.calls) == 1                                              # nothing was written
    sql, params = s.calls[0]
    assert "r.user_id = cast(:u as uuid)" in sql and params["u"] == "user-1"
    assert "c.roadmap_id = cast(:r as uuid)" in sql                      # the concept must belong to THIS roadmap


@pytest.mark.parametrize("done,status", [(True, "done"), (False, "not_started")])
def test_set_done_upserts_the_whole_concept_row(done, status):
    rid, cid = uuid4(), uuid4()
    s = RecordingSession([(1,)], [NOW], [(5,)], [(cid,)] if done else [])   # ownership ok, upsert -> updated_at, concept count, done ids
    saved = asyncio.run(progress_repo.set_done(s, rid, cid, "user-1", done))
    upsert_sql, params = s.calls[1]
    assert upsert_sql.startswith("insert into progress")
    assert "on conflict (user_id, concept_id, segment_ref) do update" in upsert_sql
    assert params["st"] == status and params["u"] == "user-1" and params["c"] == str(cid) and params["r"] == str(rid)
    assert "segment_ref" in upsert_sql and "''" in upsert_sql             # '' = the whole concept
    assert isinstance(saved, ProgressSaved) and saved.done is done and saved.updated_at == NOW
    assert saved.progress.total == 5 and saved.progress.done == (1 if done else 0)
    assert saved.progress.percent == (20 if done else 0)


def test_load_summary_only_counts_this_users_whole_concept_rows():
    cid = uuid4()
    s = RecordingSession([(8,)], [(cid,)])
    summary = asyncio.run(progress_repo.load_summary(s, uuid4(), "user-2"))
    assert (summary.total, summary.done, summary.percent) == (8, 1, 12)
    sql, params = s.calls[1]
    assert "user_id = cast(:u as uuid)" in sql and "status = 'done'" in sql and "segment_ref = ''" in sql
    assert params["u"] == "user-2"


def test_list_roadmaps_computes_percent_in_python():
    rid = uuid4()
    row = {"id": rid, "title": "RAG", "topics": ["RAG"], "status": "ready", "created_at": NOW, "modules": 7, "prepared_modules": 2, "concepts": 31, "done": 4}
    empty = {"id": uuid4(), "title": "New", "topics": ["x"], "status": "failed", "created_at": NOW, "modules": 0, "prepared_modules": 0, "concepts": 0, "done": 0}
    s = RecordingSession([row, empty])
    items = asyncio.run(progress_repo.list_roadmaps(s, "user-1"))
    assert [i.id for i in items][0] == rid
    assert (items[0].done, items[0].concepts, items[0].percent, items[0].prepared_modules) == (4, 31, 12, 2)
    assert items[1].percent == 0                                           # no concepts: 0, not a division error
    sql, params = s.calls[0]
    assert "where (r.user_id = cast(:u as uuid)" in sql and "order by r.created_at desc" in sql and params == {"u": "user-1"}


# ---------------------------------------------------------------- HTTP layer

@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(roadmaps.router)
    state = type("S", (), {"commits": 0, "set_calls": [], "saved": None, "listed": [], "list_user": None})()

    class FakeSession:
        async def commit(self):
            state.commits += 1

    async def fake_session():
        yield FakeSession()

    async def fake_user():
        return "user-1"

    async def set_done(session, rid, cid, uid, done):
        state.set_calls.append((rid, cid, uid, done))
        return state.saved

    async def list_roadmaps(session, uid):
        state.list_user = uid
        return state.listed

    app.dependency_overrides[get_session] = fake_session
    app.dependency_overrides[deps.current_user_id] = fake_user
    monkeypatch.setattr(roadmaps.progress_repo, "set_done", set_done)
    monkeypatch.setattr(roadmaps.progress_repo, "list_roadmaps", list_roadmaps)
    return TestClient(app), state


def test_put_progress_saves_commits_and_returns_new_totals(api):
    client, state = api
    rid, cid = uuid4(), uuid4()
    state.saved = ProgressSaved(concept_id=cid, done=True, updated_at=NOW, progress=summarize(10, [cid]))
    r = client.put(f"/roadmaps/{rid}/progress/{cid}", json={"done": True})
    assert r.status_code == 200
    body = r.json()
    assert body["done"] is True and body["progress"]["done"] == 1 and body["progress"]["percent"] == 10
    assert body["progress"]["done_concept_ids"] == [str(cid)]
    assert state.set_calls == [(rid, cid, "user-1", True)] and state.commits == 1


def test_put_progress_can_untick(api):
    client, state = api
    rid, cid = uuid4(), uuid4()
    state.saved = ProgressSaved(concept_id=cid, done=False, updated_at=NOW, progress=summarize(10, []))
    r = client.put(f"/roadmaps/{rid}/progress/{cid}", json={"done": False})
    assert r.status_code == 200 and r.json()["done"] is False and state.set_calls[0][3] is False


def test_put_progress_404_when_the_concept_is_not_theirs_and_nothing_is_committed(api):
    client, state = api
    state.saved = None
    r = client.put(f"/roadmaps/{uuid4()}/progress/{uuid4()}", json={"done": True})
    assert r.status_code == 404 and state.commits == 0


@pytest.mark.parametrize("body", [{}, {"done": "maybe"}, {"done": None}, []])
def test_put_progress_rejects_a_bad_body(api, body):
    client, state = api
    r = client.put(f"/roadmaps/{uuid4()}/progress/{uuid4()}", json=body)
    assert r.status_code == 422 and state.set_calls == []


def test_put_progress_rejects_a_bad_id(api):
    client, state = api
    assert client.put(f"/roadmaps/{uuid4()}/progress/not-a-uuid", json={"done": True}).status_code == 422
    assert state.set_calls == []


def test_get_roadmaps_lists_for_the_current_user_only(api):
    client, state = api
    assert client.get("/roadmaps").json() == {"roadmaps": []}              # empty state: an empty list, not an error
    assert state.list_user == "user-1"
    state.listed = [RoadmapListItem(id=uuid4(), title="RAG", topics=["RAG"], status="ready", created_at=NOW, modules=7, prepared_modules=2,
                                    concepts=31, done=4, percent=12)]
    body = client.get("/roadmaps").json()
    assert len(body["roadmaps"]) == 1
    assert {"id", "title", "topics", "status", "created_at", "modules", "prepared_modules", "concepts", "done", "percent"} <= set(body["roadmaps"][0])


# ---------------------------------------------------------------- views carry progress

def test_views_default_to_no_progress_and_accept_it():
    cid = uuid4()
    view = RoadmapView(id=uuid4(), title="t", topics=["t"], status="ready", learner_profile=None, modules=[], concepts=[], edges=[], study_order=[])
    assert view.progress == ProgressSummary()                              # old data and old tests still load
    assert PathView(roadmap_id=uuid4(), steps=[]).progress.total == 0
    with_progress = view.model_copy(update={"progress": summarize(3, [cid])})
    assert with_progress.model_dump(mode="json")["progress"]["percent"] == 33
