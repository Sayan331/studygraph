"""
test_erase.py - deleting stored content: the table inventory, who is refused, and what the API answers. No database: the SQL itself is proven on the
real database server, rolled back, by `python -m scripts.smoke_erase_db`.
"""
import asyncio
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import quota
from app.api import deps
from app.auth import AuthUser
from app.db import erase_repo, quota_repo, repo
from app.db.repo import RoadmapAccess
from app.db.session import get_session
from app.limits import get_limits
from app.main import app
from app.schemas.curated import RoadmapHeader
from app.schemas.profile import Intake
from app.settings import get_settings

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
USER = str(uuid4())


def sql_of(path: Path) -> str:
    return "\n".join(re.sub(r"--.*", "", line) for line in path.read_text(encoding="utf-8").splitlines())


def test_every_table_is_listed_with_what_deleting_does_to_it():
    """If this fails a migration added a table: decide in app/db/erase_repo.py what a delete does to it."""
    created = {name for path in MIGRATIONS.glob("*.sql") for name in re.findall(r"create table (?:public\.)?(\w+)", sql_of(path))}
    listed = (erase_repo.ROADMAP_TABLES + erase_repo.EMPTIED_TABLES + erase_repo.NAMED_CACHE_TABLES + erase_repo.PERSON_TABLES
              + erase_repo.KEPT_TABLES)
    assert len(listed) == len(set(listed)), "a table is listed twice"
    assert created == set(listed), f"not listed: {sorted(created - set(listed))}; listed but not created: {sorted(set(listed) - created)}"


def test_every_table_a_delete_empties_is_guarded_against_later_writes():
    sql = sql_of(MIGRATIONS / "014_m10_storage_and_delete.sql")
    guarded = set(re.findall(r"create trigger keep_erased_empty before [a-z ]+ on public\.(\w+)", sql))
    assert guarded == set(erase_repo.ROADMAP_TABLES) | set(erase_repo.EMPTIED_TABLES)


def test_a_blank_topic_is_refused_because_an_empty_title_means_deleted():
    for topics in ([""], ["   "], ["RAG", " "]):
        with pytest.raises(ValidationError):
            Intake(topics=topics)
    assert Intake(topics=["RAG"]).topics == ["RAG"]


def test_the_title_of_a_new_roadmap_is_never_blank():
    class Session:
        def __init__(self):
            self.titles = []

        async def execute(self, statement, params=None):
            if "title" in (params or {}):
                self.titles.append(params["title"])

    session = Session()
    asyncio.run(repo.create_roadmap_and_job(session, USER, Intake(topics=[" " * 250 + "RAG", "  SQL "])))
    assert session.titles == ["RAG, SQL"]


def test_every_way_of_saving_a_title_refuses_an_empty_one():
    """The importer's file is the other place a title comes from (a learner's intake is covered above and below)."""
    header = {"format": "curated-roadmap-v1", "topics": [" ML "], "stages": [1], "modules": [1], "concepts": [1]}
    for blank in ("", "   ", "\n\t"):
        with pytest.raises(ValidationError):
            RoadmapHeader(title=blank, **header)
    assert RoadmapHeader(title="  ML  ", **header).title == "ML"


def test_a_job_counts_as_running_for_as_long_here_as_for_the_quotas():
    """A delete and a new job use the same number, and it covers the longest planning job."""
    assert quota.stuck_minutes() >= max(get_limits().per_user.stuck_after_minutes, get_settings().planning_deadline_seconds // 60)


# ---------------------------------------------------------------- the rules, with the SQL faked

class World:
    def __init__(self):
        self.access = RoadmapAccess(is_owner=True, is_sample=False)
        self.ready = True
        self.mine = ["a"]
        self.busy = False
        self.fail: Exception | None = None
        self.log: list[str] = []


@pytest.fixture
def world(monkeypatch):
    w = World()

    class Session:
        @asynccontextmanager
        async def begin(self):
            try:
                yield
            except BaseException:
                w.log.append("rolled back")
                raise
            w.log.append("committed")

    async def session():
        yield Session()

    async def user():
        return AuthUser(id=USER, dev=True)

    async def is_ready(s):
        return w.ready

    async def lock_user(s, uid):
        w.log.append("locked the learner")

    async def access(s, rid, uid):
        return w.access

    async def lock_deletable(s, uid, rid=None):
        return list(w.mine)

    async def require_idle(s, ids, stuck):
        if w.busy:
            raise erase_repo.Refused(409, erase_repo.BUSY)

    async def erase(s, ids):
        w.log.append("erasing")
        if w.fail:
            raise w.fail

    async def forget(s, uid):
        w.log.append("forgot the person")

    for module, name, fake in [(erase_repo, "is_ready", is_ready), (quota_repo, "lock_user", lock_user), (repo, "roadmap_access", access),
                               (erase_repo, "_lock_deletable", lock_deletable), (erase_repo, "_require_idle", require_idle),
                               (erase_repo, "_erase", erase), (erase_repo, "_forget_person", forget)]:
        monkeypatch.setattr(module, name, fake)
    app.dependency_overrides[get_session] = session
    app.dependency_overrides[deps.optional_auth_user] = user
    yield w
    app.dependency_overrides.clear()


def delete_one():
    return TestClient(app).delete(f"/roadmaps/{uuid4()}/content")


def delete_all():
    return TestClient(app).delete("/me/data")


def test_both_deletes_take_the_learners_lock_first_and_commit_once(world):
    assert delete_one().json() == {"roadmaps": 1}
    assert world.log == ["locked the learner", "erasing", "committed"]
    world.log.clear()
    assert delete_all().json() == {"roadmaps": 1}
    assert world.log == ["locked the learner", "erasing", "forgot the person", "committed"]


def test_delete_everything_with_no_roadmaps_still_forgets_the_person(world):
    world.mine = []
    assert delete_all().json() == {"roadmaps": 0}
    assert "erasing" not in world.log and "forgot the person" in world.log


@pytest.mark.parametrize("access,status", [
    (None, 404),                                                                     # someone else's, or nothing
    (RoadmapAccess(is_owner=True, is_sample=True), 403),                             # the public sample, even for its owner
    (RoadmapAccess(is_owner=False, is_sample=True), 403),
    (RoadmapAccess(is_owner=True, is_sample=False, is_curated=True), 403),           # curated, public or not
])
def test_who_may_not_delete_a_roadmap(world, access, status):
    world.access = access
    assert delete_one().status_code == status
    assert "erasing" not in world.log and world.log[-1] == "rolled back"


@pytest.mark.parametrize("call", [delete_one, delete_all])
def test_a_running_job_stops_the_delete_before_anything_changes(world, call):
    world.busy = True
    response = call()
    assert response.status_code == 409 and response.json() == {"detail": erase_repo.BUSY}
    assert "erasing" not in world.log and "forgot the person" not in world.log and world.log[-1] == "rolled back"


@pytest.mark.parametrize("call", [delete_one, delete_all])
def test_before_the_migration_nothing_can_be_deleted(world, call):
    world.ready = False
    assert call().status_code == 503
    assert world.log == ["rolled back"]


@pytest.mark.parametrize("call", [delete_one, delete_all])
def test_a_failed_delete_is_rolled_back_and_says_so_without_leaking_content(world, call, caplog):
    world.fail = RuntimeError("row (title='My secret project') violates a constraint")
    response = call()
    assert response.status_code == 500 and response.json() == {"detail": "Deleting did not finish. Reload this page to see what is still stored."}
    assert world.log[-1] == "rolled back" and "committed" not in world.log
    assert "secret" not in caplog.text and "RuntimeError" in caplog.text


def test_my_data_says_what_is_kept_back(monkeypatch, world):
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    row = {"created_at": now, "modules": 2, "concepts": 9, "ticks": 1, "jobs": 3, "study_profile": True, "resources": False}

    async def stored(s, uid):
        rows = [row | {"id": uuid4(), "title": "Mine", "is_sample": False, "curated": False},
                row | {"id": uuid4(), "title": "Sample", "is_sample": True, "curated": False},
                row | {"id": uuid4(), "title": "Curated", "is_sample": True, "curated": True}]
        return rows, 4, 2

    monkeypatch.setattr(erase_repo, "stored", stored)
    body = TestClient(app).get("/me/data").json()
    assert [(r["title"], r["kept"]) for r in body["roadmaps"]] == [("Mine", ""), ("Sample", "public"), ("Curated", "curated")]
    assert (body["can_delete"], body["other_ticks"], body["deleted"]) == (True, 4, 2)
