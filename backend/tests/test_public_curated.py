"""
test_public_curated.py - a curated roadmap made public: the command that publishes it, who sees whose ticks, and what never leaves the server.

The routes are the real ones; the database is faked (a fake that keeps ticks per learner, as the `progress` table does). The real SQL, with the
same people (owner, visitor, second learner, signed-out stranger), is proven on temporary copies by `python -m scripts.smoke_curated_db`.
"""
import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.api import access, deps, roadmaps
from app.db import curated_repo, curated_view_repo, progress_repo, repo, stage_view_repo
from app.db.session import get_session
from app.schemas.curated_view import CuratedOverview, StageView
from app.schemas.path import PathView
from app.schemas.progress import ProgressSaved, RoadmapList, summarize
from app.schemas.roadmaps import RoadmapView
from scripts import import_roadmap as script

OWNER, VISITOR, SECOND = str(uuid4()), str(uuid4()), str(uuid4())
ROADMAP, CONCEPT, OTHER_CONCEPT = uuid4(), uuid4(), uuid4()
NOW = datetime(2026, 12, 27, tzinfo=timezone.utc)


# ---------------------------------------------------------------- ticks through the real routes

@pytest.fixture
def site(monkeypatch):
    """The app with one curated roadmap. `state.public` is the flag, `state.who` is signed in (None = signed out)."""
    app = FastAPI()
    app.include_router(roadmaps.router)
    state = type("S", (), {"public": True, "who": None, "ticks": {}})()

    def may_read(user):
        return state.public or user == OWNER

    async def load_overview(session, rid, viewer):
        if not may_read(viewer):
            return None
        return CuratedOverview(id=rid, title="t", topics=["t"], is_sample=state.public, stages=[], links=[],
                               progress=summarize(2, state.ticks.get(viewer, set())))

    async def set_done(session, rid, cid, user, done):
        if not may_read(user):
            return None
        mine = state.ticks.setdefault(user, set())
        mine.add(cid) if done else mine.discard(cid)
        return ProgressSaved(concept_id=cid, done=done, updated_at=NOW, progress=summarize(2, mine))

    class Session:
        async def commit(self):
            pass

    async def session():
        yield Session()

    async def optional_user():
        return state.who

    app.dependency_overrides[get_session] = session
    app.dependency_overrides[deps.optional_user_id] = optional_user
    monkeypatch.setattr(curated_view_repo, "load_overview", load_overview)

    async def none_built(session, roadmap_id, user_id):       # the other kind of stage roadmap: there is none here
        return None

    monkeypatch.setattr(stage_view_repo, "load_overview", none_built)
    monkeypatch.setattr(progress_repo, "set_done", set_done)
    client = TestClient(app)

    def as_(who):
        state.who = who
        return client

    return as_, state


def done_by(client) -> list[str]:
    return client.get(f"/roadmaps/{ROADMAP}/stages").json()["progress"]["done_concept_ids"]


def tick(client, concept, done=True):
    return client.put(f"/roadmaps/{ROADMAP}/progress/{concept}", json={"done": done})


def test_a_signed_out_stranger_reads_a_public_roadmap_but_cannot_tick_it(site):
    as_, state = site
    tick(as_(OWNER), CONCEPT)
    assert done_by(as_(None)) == []                                     # not the owner's ticks
    refused = tick(as_(None), CONCEPT)
    assert refused.status_code == 401 and state.ticks == {OWNER: {CONCEPT}}


def test_a_second_learner_never_sees_or_changes_anothers_ticks(site):
    as_, state = site
    tick(as_(OWNER), CONCEPT)
    tick(as_(VISITOR), OTHER_CONCEPT)
    assert done_by(as_(SECOND)) == []
    tick(as_(SECOND), CONCEPT, False)                                   # unticking what only the owner ticked
    assert done_by(as_(OWNER)) == [str(CONCEPT)]
    assert done_by(as_(VISITOR)) == [str(OTHER_CONCEPT)]


def test_unpublishing_shuts_others_out_and_keeps_their_ticks(site):
    as_, state = site
    tick(as_(VISITOR), CONCEPT)
    state.public = False
    assert as_(None).get(f"/roadmaps/{ROADMAP}/stages").status_code == 401
    assert as_(VISITOR).get(f"/roadmaps/{ROADMAP}/stages").status_code == 404
    assert tick(as_(VISITOR), CONCEPT, False).status_code == 404
    state.public = True
    assert done_by(as_(VISITOR)) == [str(CONCEPT)]


# ---------------------------------------------------------------- what may leave the server

def field_names(model: type[BaseModel], seen: set | None = None) -> set[str]:
    """Every field name a response model can put into its JSON, nested ones included."""
    seen = set() if seen is None else seen
    if model in seen:
        return set()
    seen.add(model)
    names = set(model.model_fields)
    pending = [f.annotation for f in model.model_fields.values()]
    while pending:
        kind = pending.pop()
        if isinstance(kind, type) and issubclass(kind, BaseModel):
            names |= field_names(kind, seen)
        pending.extend(getattr(kind, "__args__", ()))
    return names


@pytest.mark.parametrize("model", [CuratedOverview, StageView, RoadmapView, PathView, RoadmapList, ProgressSaved])
def test_no_public_answer_has_a_field_for_an_account(model):
    names = field_names(model)
    assert "title" in names or "progress" in names                       # the walk did find fields
    assert not [n for n in names if any(word in n.lower() for word in ("user", "email", "owner", "account"))], sorted(names)


# ---------------------------------------------------------------- the owner and the visitor in "My roadmaps"

def test_my_roadmaps_counts_the_callers_own_ticks_and_jobs_and_adds_ticked_public_ones():
    calls = []

    class Recording:
        async def execute(self, statement, params=None):
            calls.append((" ".join(str(statement).split()), params))
            return type("R", (), {"mappings": lambda self: self, "all": lambda self: []})()

    asyncio.run(progress_repo.list_roadmaps(Recording(), VISITOR))
    sql, params = calls[0]
    assert params == {"u": VISITOR}
    assert "g.user_id = cast(:u as uuid)" in sql and "jobs.user_id = cast(:u as uuid)" in sql
    assert "r.user_id = cast(:u as uuid) and (not r.is_sample or r.origin = 'curated')" in sql      # the owner keeps their published one
    assert "or (r.is_sample and exists (select 1 from progress t" in sql and "t.user_id = cast(:u as uuid)" in sql
    assert "g.user_id = r.user_id" not in sql and "jobs.user_id = r.user_id" not in sql


# ---------------------------------------------------------------- a public curated roadmap stays read-only

def test_nothing_runs_on_a_public_curated_roadmap_and_the_answer_says_nothing_about_authorship(monkeypatch):
    async def public_curated(*_):
        return repo.RoadmapAccess(is_owner=False, is_sample=True, is_curated=True)

    monkeypatch.setattr(repo, "roadmap_access", public_curated)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(access.require_writable(None, ROADMAP, VISITOR))
    assert (refused.value.status_code, refused.value.detail) == (403, access.CURATED_READ_ONLY)
    assert not [word for word in ("hand", "author", "sample", "written") if word in refused.value.detail.lower()]


# ---------------------------------------------------------------- the command

class NoDatabase:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def begin(self):
        return self


def command(monkeypatch, *, public: bool, answer: bool):
    """publish_step with the database replaced; returns what was asked and what would have been written."""
    asked, written = [], []

    async def value(x):
        return x

    monkeypatch.setattr(curated_repo, "is_ready", lambda *_: value(True))
    monkeypatch.setattr(curated_repo, "curated_roadmaps", lambda *_: value([(str(ROADMAP), "T")]))
    monkeypatch.setattr(curated_repo, "audience", lambda *_: value(curated_repo.Audience(str(ROADMAP), "A title", public, 3, 9, 2)))
    monkeypatch.setattr(curated_repo, "set_public", lambda _, rid, flag: value(written.append((rid, flag))))
    monkeypatch.setattr(script, "_agreed", lambda question: asked.append(question) or answer)
    return asked, written


@pytest.mark.parametrize("public, wanted", [(False, True), (True, False)])
@pytest.mark.parametrize("answer", [False, True])
def test_publish_and_unpublish_each_ask_before_writing(monkeypatch, capsys, public, wanted, answer):
    asked, written = command(monkeypatch, public=public, answer=answer)
    assert asyncio.run(script.publish_step(NoDatabase, None, wanted)) == 0
    assert len(asked) == 1 and written == ([(str(ROADMAP), wanted)] if answer else [])
    said = capsys.readouterr().out
    assert "A title" in said and "9 concepts" in said
    assert ("anybody can read all of it" in said) is wanted and ("all ticks are kept" in said) is not wanted


@pytest.mark.parametrize("already", [False, True])
def test_nothing_is_asked_when_there_is_nothing_to_change(monkeypatch, capsys, already):
    asked, written = command(monkeypatch, public=already, answer=True)
    asyncio.run(script.publish_step(NoDatabase, None, already))
    assert asked == [] and written == [] and "Nothing to change" in capsys.readouterr().out


def test_making_public_or_private_only_changes_the_flag():
    calls = []

    class Recording:
        async def execute(self, statement, params=None):
            calls.append(" ".join(str(statement).split()))
            return type("R", (), {"rowcount": 1})()

    asyncio.run(curated_repo.set_public(Recording(), str(ROADMAP), False))
    assert calls == ["update roadmaps set is_sample = :p where id = cast(:r as uuid) and origin = 'curated'"]


def test_only_a_curated_roadmap_can_be_published():
    class NoRow:
        async def execute(self, statement, params=None):
            return type("R", (), {"rowcount": 0})()

    with pytest.raises(curated_repo.ImportRefused):
        asyncio.run(curated_repo.set_public(NoRow(), str(uuid4()), True))


@pytest.mark.parametrize("argv", [["--publish", "--unpublish"], ["--publish", "a.json"], ["--unpublish", "--back"]])
def test_publishing_takes_no_files_and_no_other_switch(monkeypatch, capsys, argv):
    monkeypatch.setattr(script, "publish_step", lambda *_: pytest.fail("it ran"))
    assert script.main(argv) == 2 and "Usage" in capsys.readouterr().out
