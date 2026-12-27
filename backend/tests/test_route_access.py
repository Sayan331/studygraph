"""
test_route_access.py - who may call EVERY route, in one table.

Three things are checked, with the real FastAPI app and an in-memory fake of the database that behaves like our SQL does (returns nothing for a
roadmap that is not yours):
1. INVENTORY: every route of the app is in the table below. A new endpoint cannot ship without someone deciding who may call it: this test fails first.
2. MATRIX: for every route, as anonymous / a signed-in stranger / the roadmap's owner, on a private roadmap and on the sample:
   - not signed in -> 401 (except the public reads: /health, /models and the sample's roadmap and path)
   - someone else's private data -> 404 (never 403: that would confirm it exists), identical to a roadmap that does not exist
   - the sample: readable by anyone, progress ticks allowed for any signed-in user (stored under THEIR id), every other write 403, even for its owner
   - the owner's own private roadmap: success, and background jobs receive the VERIFIED user id
3. REAL TOKENS: the same app with the real auth dependency and a fake key server: a valid token gets in, a forged or missing one does not.
4. INVITE LIST: a signed-in caller whose verified email is not on ALLOWED_EMAILS ("uninvited") gets 403 on every route that starts work or
   spends quota, before anything else is looked at (so it reveals nothing about roadmaps); reading the sample, your own list and your jobs stay open.
The real SQL filters are proved against the database by `python -m scripts.smoke_ownership_db`.
"""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.algorithms import pack as pack_rules
from app.api import deps, jobs, keys, nodes, projects, roadmaps, subjects
from app.auth import AuthUser, JwksCache
from app.db import curated_view_repo, erase_repo, pack_repo, path_repo, progress_repo, project_repo, quota_repo, repo, stage_view_repo, subjects_repo
from app.db.repo import RoadmapAccess
from app.db.session import get_session
from app.main import app
from app.schemas.curated_view import CuratedOverview, StageView
from app.schemas.jobs import JobStatus
from app.schemas.path import PathView
from app.schemas.progress import ProgressSaved, RoadmapListItem, summarize
from app.schemas.projects import Finding, ProjectFindings, ReadSummary
from app.schemas.roadmaps import PrepareEstimate, RoadmapView
from app.settings import Settings, get_settings
from tests.authkit import ISSUER, Clock, Server, claims, make_key, sign

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
OWNER, STRANGER, NEWBIE = str(uuid4()), str(uuid4()), str(uuid4())
EMAIL = {OWNER: "Owner@Example.com", STRANGER: "stranger@example.com", NEWBIE: "newbie@example.com"}      # mixed case on purpose: the list is case-insensitive
INVITE_LIST = frozenset({"owner@example.com", "stranger@example.com"})                              # NEWBIE signs in fine but is not on it
KEY_HEADER = {"X-LLM-Key": "sk-test-123"}


class Roadmap:
    def __init__(self, sample: bool):
        self.id, self.module, self.concept, self.job = uuid4(), uuid4(), uuid4(), uuid4()
        self.sample = sample
        self.project, self.question = uuid4(), uuid4()          # one project of the OWNER (there is no public project)


PRIVATE, SAMPLE = Roadmap(False), Roadmap(True)


# ---------------------------------------------------------------- the table: every route and who may call it
# kind -> expected status for (private roadmap, sample roadmap) per caller; "ok" means any 2xx.
#   public    : everyone, everywhere
#   signed_in : needs a signed-in user, no roadmap involved (an uninvited user may call it)
#   invited   : needs a signed-in user ON THE INVITE LIST, no roadmap involved (an uninvited user gets 403)
#   read      : private: anon 401, stranger 404, owner ok | sample: everyone ok
#   progress  : private: anon 401, stranger 404, owner ok | sample: anon 401, any signed-in user ok
#   write     : private: anon 401, stranger 404, owner ok | sample: anon 401, everyone else 403
#   job       : anon 401, stranger 404, owner ok (jobs belong to their owner)
#   job_retry : like job, but a job of the sample is refused with 403 even for its owner
#   own       : a project has no public version: anon 401, anyone else 404, owner ok. No invitation needed to read your own.
#   own_work  : starts work on your own project: anon 401, not invited 403, a stranger 404, owner ok
#   erase     : anon 401 | private: stranger 404, owner ok | the public roadmap: 403 for everyone signed in, its owner too. No invitation needed.
EXPECT = {
    "public":    {"anon": ("ok", "ok"), "uninvited": ("ok", "ok"), "stranger": ("ok", "ok"), "owner": ("ok", "ok")},
    "signed_in": {"anon": (401, 401), "uninvited": ("ok", "ok"), "stranger": ("ok", "ok"), "owner": ("ok", "ok")},
    "invited":   {"anon": (401, 401), "uninvited": (403, 403), "stranger": ("ok", "ok"), "owner": ("ok", "ok")},
    "read":      {"anon": (401, "ok"), "uninvited": (404, "ok"), "stranger": (404, "ok"), "owner": ("ok", "ok")},
    "progress":  {"anon": (401, 401), "uninvited": (404, "ok"), "stranger": (404, "ok"), "owner": ("ok", "ok")},
    "write":     {"anon": (401, 401), "uninvited": (403, 403), "stranger": (404, 403), "owner": ("ok", 403)},
    "job":       {"anon": (401, 401), "uninvited": (404, 404), "stranger": (404, 404), "owner": ("ok", "ok")},
    "job_retry": {"anon": (401, 401), "uninvited": (403, 403), "stranger": (404, 404), "owner": ("ok", 403)},
    "own":       {"anon": (401, 401), "uninvited": (404, 404), "stranger": (404, 404), "owner": ("ok", "ok")},
    "own_work":  {"anon": (401, 401), "uninvited": (403, 403), "stranger": (404, 404), "owner": ("ok", "ok")},
    "erase":     {"anon": (401, 401), "uninvited": (404, 403), "stranger": (404, 403), "owner": ("ok", 403)},
}

# (method, path exactly as the app declares it) -> (kind, body factory, extra headers)
ROUTES = {
    ("GET", "/health"): ("public", None, {}),
    ("GET", "/health/db"): ("public", None, {}),
    ("GET", "/models"): ("public", None, {}),
    ("GET", "/me"): ("signed_in", None, {}),
    ("GET", "/me/data"): ("signed_in", None, {}),
    ("DELETE", "/me/data"): ("signed_in", None, {}),
    ("DELETE", "/roadmaps/{roadmap_id}/content"): ("erase", None, {}),
    ("POST", "/keys/test"): ("invited", None, KEY_HEADER),
    ("POST", "/roadmaps/profile"): ("invited", lambda r: {"topics": ["RAG"]}, KEY_HEADER),
    ("POST", "/roadmaps"): ("invited", lambda r: {"topics": ["RAG"]}, KEY_HEADER),
    ("GET", "/roadmaps"): ("signed_in", None, {}),
    ("GET", "/roadmaps/{roadmap_id}"): ("read", None, {}),
    ("GET", "/roadmaps/{roadmap_id}/path"): ("read", None, {}),
    ("GET", "/roadmaps/{roadmap_id}/stages"): ("read", None, {}),
    ("GET", "/roadmaps/{roadmap_id}/stages/{stage_id}"): ("read", None, {}),
    ("PUT", "/roadmaps/{roadmap_id}/progress/{concept_id}"): ("progress", lambda r: {"done": True}, {}),
    ("POST", "/roadmaps/{roadmap_id}/resolve"): ("write", lambda r: {"module_id": str(r.module)}, KEY_HEADER),
    ("POST", "/roadmaps/{roadmap_id}/path"): ("write", lambda r: {"module_id": str(r.module)}, KEY_HEADER),
    ("POST", "/roadmaps/{roadmap_id}/run"): ("write", None, KEY_HEADER),
    ("POST", "/roadmaps/{roadmap_id}/prepare"): ("write", lambda r: {"module_id": str(r.module)}, KEY_HEADER),
    ("POST", "/roadmaps/{roadmap_id}/fill_gaps"): ("write", lambda r: {"module_id": str(r.module)}, KEY_HEADER),
    ("GET", "/roadmaps/{roadmap_id}/prepare_estimate"): ("write", None, {}),
    ("POST", "/nodes/{concept_id}/regenerate"): ("write", None, KEY_HEADER),
    ("GET", "/jobs/{job_id}"): ("job", None, {}),
    ("POST", "/jobs/{job_id}/retry"): ("job_retry", None, KEY_HEADER),
    ("GET", "/projects"): ("signed_in", None, {}),
    ("GET", "/projects/repos"): ("invited", None, {}),
    ("POST", "/projects"): ("invited", lambda r: {"kind": "repo", "repo": "asha/notes"}, KEY_HEADER),
    ("GET", "/projects/{project_id}"): ("own", None, {}),
    ("POST", "/projects/{project_id}/continue"): ("own_work", None, KEY_HEADER),
    ("POST", "/projects/{project_id}/questions"): ("own_work", lambda r: {"chain": "scale"}, KEY_HEADER),
    ("POST", "/projects/{project_id}/questions/{question_id}/reason"): ("own_work", lambda r: {"reason": "It was simple."}, KEY_HEADER),
    ("POST", "/subjects/find"): ("invited", lambda r: {"form": {"wanted": ["RAG"]}}, {}),
    ("POST", "/subjects/match"): ("invited", lambda r: {"name": "RAG"}, {}),
    ("POST", "/subjects/build"): ("invited", lambda r: {"form": {}, "scope": "some",
                                                        "subjects": [{"name": "RAG", "ticked": True}]}, KEY_HEADER),
    ("GET", "/subjects/plans/{roadmap_id}"): ("own", None, {}),
    ("POST", "/subjects/plans/{roadmap_id}/continue"): ("write", None, KEY_HEADER),
    ("POST", "/subjects/plans/{roadmap_id}/stop"): ("write", None, {}),
    ("POST", "/subjects/plans/{roadmap_id}/stages/{stage}/notes"): ("write", None, KEY_HEADER),
    ("GET", "/subjects/plans/{roadmap_id}/pack"): ("own", None, {}),
    ("GET", "/subjects/plans/{roadmap_id}/pack/{stage}/{part}"): ("own", None, {}),
    ("POST", "/subjects/plans/{roadmap_id}/pack/{stage}/{part}"): ("write", lambda r: {"topics": []}, {}),
}


def real_routes() -> set[tuple[str, str]]:
    """Every (method, path) the app serves. This FastAPI version keeps included routers as nested objects, so walk them (adding any include prefix);
    the walk must find routes in more than one router or the inventory test below would pass on an empty set."""
    found: set[tuple[str, str]] = set()

    def walk(routes, prefix: str) -> None:
        for r in routes:
            if isinstance(r, APIRoute):
                found.update((m, prefix + r.path) for m in r.methods if m not in ("HEAD", "OPTIONS"))
            elif hasattr(r, "original_router"):
                walk(r.original_router.routes, prefix + (r.include_context.prefix or ""))

    walk(app.routes, "")
    return found


def test_every_route_is_in_the_access_table():
    """If this fails you added (or renamed) an endpoint: add it to ROUTES with the kind of access it needs, and write down who may call it."""
    assert real_routes() == set(ROUTES), f"missing from the table: {sorted(real_routes() - set(ROUTES))}; in the table but not in the app: {sorted(set(ROUTES) - real_routes())}"


# ---------------------------------------------------------------- the fake world

class World:
    def __init__(self):
        self.identity: str | None = None
        self.tasks: list[dict] = []
        self.saved_progress: list[tuple[str, str, bool]] = []
        self.erased: list[str] = []                        # roadmap ids whose content a delete reached
        self.forgotten: list[str] = []                     # users whose ticks and settings a delete reached
        self.by_id = {r.id: r for r in (PRIVATE, SAMPLE)}

    def of(self, rid) -> Roadmap | None:
        return self.by_id.get(UUID(str(rid)))

    def access(self, rid, user) -> RoadmapAccess | None:
        r = self.of(rid)
        if r is None:
            return None
        owner = user is not None and user == OWNER
        return RoadmapAccess(is_owner=owner, is_sample=r.sample) if (owner or r.sample) else None


def view(r: Roadmap) -> RoadmapView:
    return RoadmapView(id=r.id, title="t", topics=["t"], status="ready", learner_profile=None, modules=[], concepts=[], edges=[], study_order=[], is_sample=r.sample)


@pytest.fixture
def world(monkeypatch):
    for name in ("APP_ENV", "ALLOW_DEV_BYPASS", "DEV_USER_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(get_settings(), "projects_enabled", True)
    monkeypatch.setattr(get_settings(), "subjects_enabled", True)
    monkeypatch.setattr(get_settings(), "subject_cores", False)
    w = World()

    class FakeSession:
        @asynccontextmanager
        async def begin(self):
            yield

        async def commit(self):
            pass

        async def execute(self, *a, **k):
            raise AssertionError("a route reached the database without going through a faked repo function")

    async def session():
        yield FakeSession()

    async def optional_auth_user():
        """Who the 'token' says is calling: a verified email (mixed case) and nothing else."""
        return None if w.identity is None else AuthUser(id=w.identity, email=EMAIL[w.identity], email_verified=True)

    app.dependency_overrides[get_session] = session
    app.dependency_overrides[deps.optional_auth_user] = optional_auth_user
    monkeypatch.setattr(deps, "invited_emails", lambda: INVITE_LIST)

    async def roadmap_access(s, rid, uid):
        return w.access(rid, uid)

    async def load_roadmap(s, rid, viewer):
        return view(w.of(rid)) if w.access(rid, viewer) else None

    async def load_path(s, rid, viewer, module_id=None):
        return PathView(roadmap_id=rid, steps=[]) if w.access(rid, viewer) else None

    async def load_overview(s, rid, viewer):
        if not w.access(rid, viewer):
            return None
        return CuratedOverview(id=rid, title="t", topics=["t"], stages=[], links=[])

    async def load_stage(s, rid, stage_id, viewer):
        if not w.access(rid, viewer):
            return None
        return StageView(stage_id=stage_id, title="t", roadmap=view(w.of(rid)), steps=[], outside=[])

    async def module_exists(s, rid, uid, mid):
        r = w.of(rid)
        a = w.access(rid, uid)
        return bool(r and a and a.is_owner and r.module == mid)

    async def module_ids(s, rid, uid):
        a = w.access(rid, uid)
        return [str(w.of(rid).module)] if a and a.is_owner else []

    async def concept_location(s, cid, uid):
        for r in w.by_id.values():
            if r.concept == cid and uid == OWNER:
                return (r.id, r.module, False)
        return None

    async def not_prepared(s, **ids):
        return False

    async def roadmap_of_concept(s, cid):
        return next((r.id for r in w.by_id.values() if r.concept == cid), None)

    async def get_job(s, jid, uid):
        for r in w.by_id.values():
            if r.job == jid and uid == OWNER:
                return JobStatus(id=jid, roadmap_id=r.id, kind="generate", status="failed", created_at=NOW, updated_at=NOW)
        return None

    async def load_resume_state(s, rid, uid):
        return type("R", (), {"intake": object()})()

    async def no(*a, **k):
        return False

    async def new_job(s, rid, uid, *a, **k):
        return uuid4()

    async def create_roadmap_and_job(s, uid, intake):
        return uuid4(), uuid4()

    async def noop(*a, **k):
        return None

    async def set_done(s, rid, cid, uid, done):
        if not w.access(rid, uid):
            return None
        w.saved_progress.append((uid, str(cid), done))
        return ProgressSaved(concept_id=cid, done=done, updated_at=NOW, progress=summarize(1, [cid] if done else []))

    async def list_roadmaps(s, uid):
        return [RoadmapListItem(id=PRIVATE.id, title="t", topics=["t"], status="ready", created_at=NOW, modules=1, prepared_modules=1, concepts=1, done=0, percent=0)] if uid == OWNER else []

    async def prepare_numbers(s, rid, mid, uid):
        return {"steps": 1, "resolved": 1, "built": 1, "roadmap_credits_used": 0, "cycle_credits_used": 0}

    def estimate(**k):
        return PrepareEstimate(steps=1, already_prepared=True, max_credits=0, roadmap_credits_left=1, roadmap_credit_cap=1, cycle_credits_left=1)

    async def ask_questions(intake, provider, api_key):
        return type("Q", (), {"value": type("V", (), {"questions": ["q"], "model_dump": lambda self: {}})()})()

    async def complete(**k):
        return type("C", (), {"model": "m", "text": "ok", "tokens_in": 1, "tokens_out": 1, "seconds": 0.1})()

    async def db_ok():
        return {"database": True, "pgvector": True}

    async def yes(*a, **k):
        return True

    async def stored(s, uid):
        return [], 0, 0

    async def lock_deletable(s, uid, rid=None):
        mine = [r for r in (PRIVATE, SAMPLE) if uid == OWNER and not r.sample]
        return [str(r.id) for r in mine if rid is None or r.id == rid]

    async def erase(s, ids):
        w.erased.extend(ids)

    async def forget(s, uid):
        w.forgotten.append(uid)

    async def load_project(s, pid, uid):
        if uid != OWNER or pid != PRIVATE.project:
            return None
        summary = ReadSummary()
        finding = Finding(id="d1", kind="decision", name="A list", file="a.py", start=1, end=1, quote="items = []")
        return {"id": pid, "roadmap_id": PRIVATE.id, "kind": "repo", "name": "asha/notes", "repo_url": "https://github.com/asha/notes",
                "commit_sha": "abc", "my_part": "", "answers": {}, "findings": ProjectFindings(findings=[finding], read=summary)}

    async def project_questions(s, pid):
        return [{"id": PRIVATE.question, "chain": "decisions", "position": 1, "question": "Why a list?", "answer": "a", "checks": "",
                 "mistake": "", "label": "seen_in_code", "links": [], "my_reason": ""}]

    async def no_job(*a, **k):
        return None

    async def none_kept(*a, **k):
        return []

    async def nothing_stored(*a, **k):
        return 0

    async def create_project(*a, **k):
        return uuid4(), uuid4()

    async def rewrite(*a, **k):
        return "I used a list because it was simple to read."

    class FakeGitHub:
        async def list_repos(self, user):
            return []

        async def close(self):
            pass

    app.dependency_overrides[projects.github_client] = FakeGitHub
    app.dependency_overrides[subjects.embedder] = lambda: None          # no core is looked up while SUBJECT_CORES is off

    async def load_built(s, rid, uid):
        if uid != OWNER or w.of(rid) is not PRIVATE:
            return None
        chat = getattr(w, "chat", False)                # only the prompt pack's routes are asked about a roadmap the learner's chat writes
        return {"analysis": {"scope": "some", "subjects": []} | ({"writer": "chat"} if chat else {}), "intake": {}, "plan": {}, "status": "ready", "job": None,
                "stages": [{"slug": "rag", "title": "RAG", "state": "ready", "level": None, "basic": False,
                            "plan": {"outline": {}, "core": {"subject": "rag", "version": 1}, "personal": {"state": "failed"}}}]}

    async def nothing_used_today(s, uid):              # the prompt pack's daily limits
        return 0, 0

    async def no_lock(s, uid):
        pass

    async def counted(s, rid, uid, checks):
        return True

    async def one_pack_topic(s, rid):
        return {"rag": [pack_rules.Topic(id="rag.one", concept_id=str(uuid4()), title="One", level="core")]}

    async def one_stage_counts(s, rid):
        return {"rag": (2, 0, 60)}

    async def no_jobs(s, rid):
        return []

    async def new_roadmap(s, uid, **_):
        return uuid4()

    async def one_stopped(s, rid):
        return 1

    async def notes_of(s, rid):
        return {}, [], None

    async def no_version(s, subject, version):
        return None

    async def nothing(*args):
        return None

    def task(name):
        async def run(**kwargs):
            w.tasks.append({"task": name, **kwargs})
        return run

    for mod, name, fn in [
        (repo, "roadmap_access", roadmap_access), (repo, "load_roadmap", load_roadmap), (path_repo, "load_path", load_path),
        (curated_view_repo, "load_overview", load_overview), (curated_view_repo, "load_stage", load_stage),
        (stage_view_repo, "load_overview", nothing), (stage_view_repo, "load_stage", nothing),
        (repo, "module_exists", module_exists), (repo, "is_prepared_by_core", not_prepared), (repo, "module_ids", module_ids), (repo, "concept_location", concept_location),
        (repo, "roadmap_of_concept", roadmap_of_concept), (repo, "get_job", get_job),
        (repo, "load_resume_state", load_resume_state), (repo, "has_active_job", no), (repo, "has_saved_work", no), (repo, "create_resolve_job", new_job),
        (repo, "create_build_job", new_job), (repo, "create_fill_job", new_job), (repo, "create_job", new_job),
        (repo, "create_roadmap_and_job", create_roadmap_and_job), (repo, "set_roadmap_status", noop),
        (progress_repo, "set_done", set_done), (progress_repo, "list_roadmaps", list_roadmaps),
        (project_repo, "load", load_project), (project_repo, "questions", project_questions), (project_repo, "latest_job", no_job),
        (project_repo, "listing", none_kept), (project_repo, "count_standalone", nothing_stored), (project_repo, "create_project", create_project),
        (project_repo, "create_job", new_job), (project_repo, "set_reason", noop), (projects, "run_project_job", task("project")),
        (projects.agent, "rewrite", rewrite),
        (erase_repo, "is_ready", yes), (erase_repo, "stored", stored), (quota_repo, "lock_user", noop),
        (erase_repo, "_lock_deletable", lock_deletable), (erase_repo, "_require_idle", noop), (erase_repo, "_erase", erase),
        (erase_repo, "_forget_person", forget),
        (subjects_repo, "load_built", load_built), (subjects_repo, "save_analysis", noop), (subjects_repo, "create_job", new_job),
        (subjects_repo, "set_personal", noop), (subjects_repo, "notes_of", notes_of), (subjects.core_repo, "load_version", no_version),
        (subjects.stages_repo, "stage_counts", one_stage_counts), (subjects.stages_repo, "active_jobs", no_jobs),
        (subjects.stages_repo, "stop_jobs", one_stopped), (subjects.stages_repo, "set_stage", noop), (subjects.stages_repo, "set_status", noop),
        (subjects.stages_repo, "create_notes_job", new_job), (subjects.stages_repo, "create_roadmap", new_roadmap),
        (subjects.stages_repo, "add_stage", noop), (subjects, "run_build_job", task("build")), (subjects, "run_notes_job", task("notes")),
        (pack_repo, "load_topics", one_pack_topic),
        (pack_repo, "lock_day", no_lock), (pack_repo, "used_today", nothing_used_today), (pack_repo, "count_upload", counted),
        (roadmaps, "prepare_numbers", prepare_numbers), (roadmaps, "estimate_prepare", estimate),
        (roadmaps.profiler, "ask_questions", ask_questions), (keys, "complete", complete),
        (roadmaps, "run_resolve_job", task("resolve")), (roadmaps, "run_build_path_job", task("build_path")),
        (roadmaps, "run_roadmap_job", task("run")), (roadmaps, "run_fill_job", task("fill")), (roadmaps, "run_generate_job", task("generate")),
        (jobs, "run_generate_job", task("retry")), (nodes, "run_fill_job", task("regenerate")),
        (__import__("app.main", fromlist=["x"]), "check_database", db_ok),
    ]:
        monkeypatch.setattr(mod, name, fn)
    yield w
    app.dependency_overrides.clear()


WHO = {"anon": None, "uninvited": NEWBIE, "stranger": STRANGER, "owner": OWNER}


def call(client: TestClient, method: str, template: str, target: Roadmap, extra_headers: dict, body):
    path = template.format(roadmap_id=target.id, concept_id=target.concept, job_id=target.job, stage_id="one", stage="rag", part=1, project_id=target.project,
                           question_id=target.question)
    if template == "/projects/repos":
        path += "?username=asha"
    if template == "/roadmaps/{roadmap_id}/prepare_estimate":
        path += f"?module_id={target.module}"
    return client.request(method, path, json=body(target) if body else None, headers=extra_headers)


def status_matches(actual: int, expected) -> bool:
    return 200 <= actual < 300 if expected == "ok" else actual == expected


CASES = [(route, who, target) for route in ROUTES for who in WHO for target in ("private", "sample")]


@pytest.mark.parametrize("route,who,target", CASES, ids=[f"{m} {p} | {w} | {t}" for (m, p), w, t in CASES])
def test_access_matrix(world, route, who, target):
    method, template = route
    kind, body, headers = ROUTES[route]
    if kind in ("public", "signed_in", "invited", "own", "own_work") and target == "sample":
        pytest.skip("no roadmap involved: the private case is the whole test")
    world.identity = WHO[who]
    world.chat = "/pack" in template
    roadmap = PRIVATE if target == "private" else SAMPLE
    response = call(TestClient(app), method, template, roadmap, headers, body)
    expected = EXPECT[kind][who][0 if target == "private" else 1]
    assert status_matches(response.status_code, expected), f"expected {expected}, got {response.status_code}: {response.text[:200]}"


def test_a_stranger_cannot_tell_a_private_roadmap_from_one_that_does_not_exist(world):
    world.identity = STRANGER
    c = TestClient(app)
    for template, method, body in [("/roadmaps/{}", "GET", None), ("/roadmaps/{}/path", "GET", None), ("/roadmaps/{}/stages", "GET", None),
                                   ("/roadmaps/{}/stages/one", "GET", None)]:
        real = c.request(method, template.format(PRIVATE.id))
        missing = c.request(method, template.format(uuid4()))
        assert (real.status_code, real.json()) == (missing.status_code, missing.json()) == (404, {"detail": real.json()["detail"]})
    real = c.put(f"/roadmaps/{PRIVATE.id}/progress/{PRIVATE.concept}", json={"done": True})
    missing = c.put(f"/roadmaps/{uuid4()}/progress/{uuid4()}", json={"done": True})
    assert (real.status_code, real.json()) == (missing.status_code, missing.json())
    real = c.get(f"/jobs/{PRIVATE.job}")
    missing = c.get(f"/jobs/{uuid4()}")
    assert (real.status_code, real.json()) == (missing.status_code, missing.json())


def test_anonymous_and_signed_in_see_the_sample_without_the_test_intake(world):
    for identity in (None, STRANGER):
        world.identity = identity
        r = TestClient(app).get(f"/roadmaps/{SAMPLE.id}")
        assert r.status_code == 200 and r.json()["is_sample"] is True and r.json()["learner_profile"] is None


def test_progress_on_the_sample_is_stored_under_the_callers_own_id(world):
    world.identity = STRANGER
    r = TestClient(app).put(f"/roadmaps/{SAMPLE.id}/progress/{SAMPLE.concept}", json={"done": True})
    assert r.status_code == 200
    assert world.saved_progress == [(STRANGER, str(SAMPLE.concept), True)]          # not the sample owner's id


def test_background_jobs_receive_the_verified_user_id_not_a_body_field(world):
    world.identity = OWNER
    c = TestClient(app)
    for template, body in [("/roadmaps/{}/resolve", {"module_id": str(PRIVATE.module), "user_id": STRANGER}),
                           ("/roadmaps/{}/path", {"module_id": str(PRIVATE.module)}), ("/roadmaps/{}/prepare", {"module_id": str(PRIVATE.module)}),
                           ("/roadmaps/{}/fill_gaps", {"module_id": str(PRIVATE.module)}), ("/roadmaps/{}/run", None)]:
        assert c.post(template.format(PRIVATE.id), json=body, headers=KEY_HEADER).status_code == 202
    assert c.post(f"/nodes/{PRIVATE.concept}/regenerate", headers=KEY_HEADER).status_code == 202
    assert c.post(f"/jobs/{PRIVATE.job}/retry", headers=KEY_HEADER).status_code == 202
    assert c.post("/roadmaps", json={"topics": ["RAG"]}, headers=KEY_HEADER).status_code == 202
    assert len(world.tasks) == 8 and {t["user_id"] for t in world.tasks} == {OWNER}


def test_a_refused_write_starts_nothing(world):
    for identity in (STRANGER, OWNER, None):
        world.identity = identity
        c = TestClient(app)
        c.post(f"/roadmaps/{SAMPLE.id}/run", headers=KEY_HEADER)
        c.post(f"/roadmaps/{SAMPLE.id}/prepare", json={"module_id": str(SAMPLE.module)}, headers=KEY_HEADER)
        c.post(f"/nodes/{SAMPLE.concept}/regenerate", headers=KEY_HEADER)
        if identity != OWNER:
            c.post(f"/roadmaps/{PRIVATE.id}/run", headers=KEY_HEADER)                  # someone else's private roadmap
    assert world.tasks == []


def test_a_stranger_cannot_delete_anything(world):
    c = TestClient(app)
    for identity in (None, STRANGER, NEWBIE):
        world.identity = identity
        for roadmap in (PRIVATE, SAMPLE):
            assert c.delete(f"/roadmaps/{roadmap.id}/content").status_code in (401, 403, 404)
    world.identity = STRANGER
    assert c.delete("/me/data").json() == {"roadmaps": 0}                                   # their own nothing, not the owner's roadmap
    assert world.erased == [] and world.forgotten == [STRANGER]


def test_delete_everything_reaches_only_the_callers_deletable_roadmaps(world):
    world.identity = OWNER
    assert TestClient(app).delete("/me/data").json() == {"roadmaps": 1}
    assert world.erased == [str(PRIVATE.id)] and world.forgotten == [OWNER]                 # the public one is left alone


def test_the_sample_is_never_in_my_roadmaps(world):
    world.identity = OWNER
    assert all(item["id"] != str(SAMPLE.id) for item in TestClient(app).get("/roadmaps").json()["roadmaps"])


# ---------------------------------------------------------------- real tokens through the real dependency

def test_real_tokens_through_the_real_app(world, monkeypatch):
    private, jwk = make_key()
    keys_cache = JwksCache(fetch=Server(jwk), clock=Clock())
    monkeypatch.setattr(deps, "default_keys", lambda: keys_cache)
    monkeypatch.setattr(deps, "expected_issuer", lambda: ISSUER)
    app.dependency_overrides.pop(deps.optional_auth_user)                # use the real dependency now
    c = TestClient(app)
    assert c.get("/roadmaps").status_code == 401
    assert c.get(f"/roadmaps/{SAMPLE.id}").status_code == 200                                              # the sample needs no login
    assert c.get(f"/roadmaps/{PRIVATE.id}").status_code == 401                                             # a private roadmap without a login: 401, not 404
    good = {"Authorization": f"Bearer {sign(private, claims(sub=OWNER))}"}
    assert c.get(f"/roadmaps/{PRIVATE.id}", headers=good).status_code == 200
    other = {"Authorization": f"Bearer {sign(private, claims(sub=STRANGER))}"}
    assert c.get(f"/roadmaps/{PRIVATE.id}", headers=other).status_code == 404
    forged = {"Authorization": f"Bearer {sign(make_key()[0], claims(sub=OWNER))}"}
    assert c.get(f"/roadmaps/{PRIVATE.id}", headers=forged).status_code == 401
    assert c.get(f"/roadmaps/{SAMPLE.id}", headers=forged).status_code == 401                              # a forged token is not "anonymous", even on a public page


# ---------------------------------------------------------------- the invite list with REAL tokens (the claims Supabase puts in a GitHub login)

def _invite_client(world, monkeypatch, invited=("owner@example.com",)):
    private, jwk = make_key()
    keys_cache = JwksCache(fetch=Server(jwk), clock=Clock())
    monkeypatch.setattr(deps, "default_keys", lambda: keys_cache)
    monkeypatch.setattr(deps, "expected_issuer", lambda: ISSUER)
    monkeypatch.setattr(deps, "invited_emails", lambda: frozenset(invited))
    app.dependency_overrides.pop(deps.optional_auth_user)
    return TestClient(app), private


def _bearer(private, sub=OWNER, **claim_overrides):
    return {"Authorization": f"Bearer {sign(private, claims(sub=sub, **claim_overrides))}"}


def test_invite_list_real_tokens(world, monkeypatch):
    c, private = _invite_client(world, monkeypatch)
    verified = {"email_verified": True}
    body = {"topics": ["RAG"]}
    # invited: the email matches (any case) and the provider says it is verified
    ok = _bearer(private, email="OWNER@example.com", user_metadata=verified)
    assert c.post("/roadmaps", json=body, headers={**ok, **KEY_HEADER}).status_code == 202
    # a real login whose email is NOT on the list
    other = _bearer(private, sub=STRANGER, email="someone@else.com", user_metadata=verified)
    r = c.post("/roadmaps", json=body, headers={**other, **KEY_HEADER})
    assert r.status_code == 403 and "invite-only" in r.json()["detail"]
    # the right email but NOT verified: not invited (a user must not be able to claim somebody else's address)
    for meta in ({"email_verified": False}, {"email_verified": "true"}, {}, None):
        h = _bearer(private, email="owner@example.com", user_metadata=meta)
        assert c.post("/roadmaps", json=body, headers={**h, **KEY_HEADER}).status_code == 403, meta
    # no email in the token at all
    assert c.post("/roadmaps", json=body, headers={**_bearer(private, email=None, user_metadata=verified), **KEY_HEADER}).status_code == 403
    # no login: 401, not 403
    assert c.post("/roadmaps", json=body, headers=KEY_HEADER).status_code == 401
    # the refused calls started nothing
    assert len(world.tasks) == 1


def test_an_uninvited_user_learns_nothing_from_work_routes(world, monkeypatch):
    """The invite check runs before any roadmap lookup: the answer is the same 403 for a real roadmap and for one that does not exist."""
    c, private = _invite_client(world, monkeypatch)
    h = {**_bearer(private, sub=NEWBIE, email="newbie@example.com", user_metadata={"email_verified": True}), **KEY_HEADER}
    real = c.post(f"/roadmaps/{PRIVATE.id}/run", headers=h)
    missing = c.post(f"/roadmaps/{uuid4()}/run", headers=h)
    assert (real.status_code, real.json()) == (missing.status_code, missing.json()) and real.status_code == 403
    assert world.tasks == []


def test_empty_invite_list_invites_nobody(world, monkeypatch):
    c, private = _invite_client(world, monkeypatch, invited=())
    h = {**_bearer(private, email="owner@example.com", user_metadata={"email_verified": True}), **KEY_HEADER}
    assert c.post("/roadmaps", json={"topics": ["RAG"]}, headers=h).status_code == 403
    me = c.get("/me", headers=h)
    assert me.status_code == 200 and me.json() == {"email": "owner@example.com", "email_verified": True, "invited": False}


def test_me_says_whether_you_are_invited(world, monkeypatch):
    c, private = _invite_client(world, monkeypatch)
    yes = c.get("/me", headers=_bearer(private, email="Owner@Example.com", user_metadata={"email_verified": True}))
    assert yes.json() == {"email": "Owner@Example.com", "email_verified": True, "invited": True}
    no = c.get("/me", headers=_bearer(private, email="owner@example.com"))                       # same address, but the provider did not verify it
    assert no.json()["invited"] is False and no.json()["email_verified"] is False
    assert c.get("/me").status_code == 401


def test_the_sample_and_my_own_list_stay_open_to_the_uninvited(world, monkeypatch):
    c, private = _invite_client(world, monkeypatch)
    h = _bearer(private, sub=NEWBIE, email="newbie@example.com", user_metadata={"email_verified": True})
    assert c.get(f"/roadmaps/{SAMPLE.id}", headers=h).status_code == 200
    assert c.get("/roadmaps", headers=h).status_code == 200
    assert c.put(f"/roadmaps/{SAMPLE.id}/progress/{SAMPLE.concept}", json={"done": True}, headers=h).status_code == 200


# ---- the switch for Projects: off by default; My data and deleting do not depend on it -------------------------------------------------------

def test_projects_is_off_unless_the_server_says_otherwise(monkeypatch):
    monkeypatch.delenv("PROJECTS_ENABLED", raising=False)
    plain = {"_env_file": None, "database_url": "postgresql://x", "supabase_url": "https://x.supabase.co"}
    assert Settings(**plain).projects_enabled is False
    monkeypatch.setenv("PROJECTS_ENABLED", "true")
    assert Settings(**plain).projects_enabled is True


PROJECT_ROUTES = [route for route in ROUTES if route[1].startswith("/projects")]


@pytest.mark.parametrize("route", PROJECT_ROUTES, ids=[f"{m} {p}" for m, p in PROJECT_ROUTES])
@pytest.mark.parametrize("who", WHO)
def test_while_projects_is_off_every_project_route_says_so_and_does_nothing(world, monkeypatch, route, who):
    monkeypatch.setattr(get_settings(), "projects_enabled", False)
    method, template = route
    _, body, headers = ROUTES[route]
    world.identity = WHO[who]
    response = call(TestClient(app), method, template, PRIVATE, headers, body)
    assert response.status_code == 503 and response.json() == {"detail": projects.NOT_READY}
    assert world.tasks == []


SUBJECT_ROUTES = [route for route in ROUTES if route[1].startswith("/subjects")]


@pytest.mark.parametrize("route", SUBJECT_ROUTES, ids=[f"{m} {p}" for m, p in SUBJECT_ROUTES])
@pytest.mark.parametrize("who", WHO)
def test_while_the_subject_form_is_off_every_subject_and_pack_route_says_so_and_does_nothing(world, monkeypatch, route, who):
    monkeypatch.setattr(get_settings(), "subjects_enabled", False)
    method, template = route
    _, body, headers = ROUTES[route]
    world.identity, world.chat = WHO[who], True
    response = call(TestClient(app), method, template, PRIVATE, headers, body)
    assert response.status_code == 503 and response.json() == {"detail": subjects.NOT_READY}
    assert world.tasks == []


def test_while_projects_is_off_my_data_and_deleting_still_work_and_health_says_off(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "projects_enabled", False)
    world.identity = OWNER
    client = TestClient(app)
    for method, path in (("GET", "/me/data"), ("DELETE", f"/roadmaps/{PRIVATE.id}/content"), ("DELETE", "/me/data")):
        assert 200 <= client.request(method, path).status_code < 300, (method, path)
    assert client.get("/health").json()["projects"] is False
    monkeypatch.setattr(get_settings(), "projects_enabled", True)
    assert client.get("/health").json()["projects"] is True

