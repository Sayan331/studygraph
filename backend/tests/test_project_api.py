"""
test_project_api.py - what the project routes do with what a learner types: cleaning, the limit of five, "My real reason was", refusals.
"""
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import quota
from app.api import deps, projects
from app.db import erase_repo, project_repo
from app.db.session import get_session
from app.llm import gateway
from app.main import app
from app.schemas.projects import Finding, Passage, ProjectFindings, ReadSummary
from app.settings import get_settings
from tests.fakes_projects import FAKE_KEY, FakeGitHub, FakeModel

KEY = {"X-LLM-Key": "sk-learner-key"}
USER = "11111111-1111-1111-1111-111111111111"


class World:
    def __init__(self):
        self.ready, self.kept = True, 0
        self.created: list[dict] = []
        self.jobs: list[dict] = []
        self.saved: list[dict] = []
        self.project_id, self.question_id, self.other_question = uuid4(), uuid4(), uuid4()
        self.hub = FakeGitHub()


@pytest.fixture
def world(monkeypatch):
    w = World()

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield

        async def commit(self):
            pass

    async def session():
        yield Session()

    app.dependency_overrides[get_session] = session
    monkeypatch.setattr(get_settings(), "projects_enabled", True)
    app.dependency_overrides[deps.invited_user_id] = lambda: USER
    app.dependency_overrides[deps.current_user_id] = lambda: USER
    app.dependency_overrides[projects.github_client] = lambda: w.hub.client()

    async def ready(_s):
        return w.ready

    async def admit(*_a):
        return None

    async def count(_s, _u):
        return w.kept

    async def create_project(_s, user_id, **fields):
        w.created.append(fields)
        return uuid4(), uuid4()

    async def create_job(*_a):
        return uuid4()

    async def job(**kwargs):
        w.jobs.append(kwargs)

    async def load(_s, project_id, user_id):
        if project_id != w.project_id:
            return None
        reason = Passage(file="README.md", start=1, end=1, quote="A list because it is enough for now.")
        found = Finding(id="d1", kind="decision", name="A list", file="a.py", start=1, end=1, quote="items = []", reason=reason)
        return {"id": project_id, "roadmap_id": uuid4(), "kind": "repo", "name": "asha/notes", "repo_url": "https://github.com/asha/notes",
                "commit_sha": "abc", "my_part": "", "answers": {}, "findings": ProjectFindings(findings=[found], read=ReadSummary(numbers=["5"]))}

    def row(qid, chain):
        return {"id": qid, "chain": chain, "position": 1, "question": "Why a list?", "answer": "The old answer stays here.", "checks": "",
                "mistake": "", "label": "seen_in_code", "links": [{"text": "a.py, line 1", "url": None, "finding": "d1"}], "my_reason": ""}

    async def questions(_s, _p):
        return [row(w.question_id, "decisions"), row(w.other_question, "scale")]

    async def set_reason(_s, _p, question_id, **fields):
        w.saved.append(fields)

    for module, name, fake in [(erase_repo, "is_ready", ready), (quota, "admit", admit), (project_repo, "count_standalone", count),
                               (project_repo, "create_project", create_project), (project_repo, "create_job", create_job),
                               (project_repo, "load", load), (project_repo, "questions", questions), (project_repo, "set_reason", set_reason),
                               (projects, "run_project_job", job)]:
        monkeypatch.setattr(module, name, fake)
    model = FakeModel()
    w.model = model
    monkeypatch.setattr(gateway, "_request", model.request)
    yield w
    app.dependency_overrides.clear()


def post(path: str, body: dict):
    return TestClient(app).post(path, json=body, headers=KEY)


def test_a_repository_project_is_created_with_the_note_cleaned(world):
    r = post("/projects", {"kind": "repo", "repo": "https://github.com/asha/notes.git",
                           "my_part": f"I did the search. Mail me: asha@example.com, key {FAKE_KEY}"})
    assert r.status_code == 202, r.text
    made = world.created[0]
    assert made["name"] == "asha/notes" and made["repo_url"] == "https://github.com/asha/notes"
    assert "asha@example.com" not in made["my_part"] and FAKE_KEY not in made["my_part"]
    assert world.jobs[0]["api_key"] == "sk-learner-key" and "sk-learner-key" not in r.text


def test_a_description_is_cleaned_and_must_still_say_something(world):
    answers = {"problem": "Slow search at https://my.site/demo", "my_part": "All of it, call 9876543210", "tools_and_why": "Python"}
    assert post("/projects", {"kind": "description", "name": "Notes app", "answers": answers}).status_code == 202
    stored = world.created[0]["answers"]
    assert "my.site" not in stored["problem"] and "9876543210" not in stored["my_part"]
    only_contacts = answers | {"tools_and_why": "   "}
    assert post("/projects", {"kind": "description", "name": "Notes app", "answers": only_contacts}).status_code == 400
    assert post("/projects", {"kind": "description", "name": "Notes app"}).status_code == 422
    assert len(world.created) == 1


@pytest.mark.parametrize("repo", ["https://gitlab.com/a/b", "http://169.254.169.254/latest", "asha/.."])
def test_an_address_that_is_not_a_github_repository_starts_nothing(world, repo):
    r = post("/projects", {"kind": "repo", "repo": repo})
    assert r.status_code == 400 and "not a GitHub repository" in r.json()["detail"]
    assert world.created == [] and world.jobs == [] and world.hub.paths == []


def test_five_projects_are_the_most(world):
    world.kept = 5
    r = post("/projects", {"kind": "repo", "repo": "asha/notes"})
    assert r.status_code == 409 and "5 projects" in r.json()["detail"] and world.jobs == []


def test_before_the_migration_the_routes_say_so(world):
    world.ready = False
    c = TestClient(app)
    for response in (c.get("/projects"), post("/projects", {"kind": "repo", "repo": "asha/notes"}), c.get(f"/projects/{world.project_id}")):
        assert response.status_code == 503 and "not switched on" in response.json()["detail"]


def test_the_repository_list_tells_the_limit_in_plain_words(world):
    r = TestClient(app).get("/projects/repos?username=asha")
    assert r.status_code == 200 and r.json()["repos"][0]["full_name"] == "asha-example/notes-search"
    world.hub = FakeGitHub(requests_left=0)
    r = TestClient(app).get("/projects/repos?username=asha")
    assert r.status_code == 429 and "Try again in about" in r.json()["detail"] and r.headers["retry-after"]
    assert TestClient(app).get("/projects/repos?username=a/b").status_code == 400


def reason_url(world, question=None) -> str:
    return f"/projects/{world.project_id}/questions/{question or world.question_id}/reason"


def test_my_real_reason_becomes_the_answer_with_only_its_language_put_right(world):
    world.model.rewrite = "It was easy to read."
    r = post(reason_url(world), {"reason": "it were easy to read"})
    assert r.status_code == 200, r.text
    assert r.json()["answer"] == "It was easy to read." and r.json()["my_reason"] == "it were easy to read"
    assert len(world.model.requests) == 1
    assert "<old_answer>" not in world.model.sent() and "<found>" not in world.model.sent()      # nothing it could add from


def test_contact_details_in_a_reason_reach_neither_the_model_nor_the_database(world):
    assert post(reason_url(world), {"reason": "It was easy to read, mail asha@example.com"}).status_code == 200
    assert "asha@example.com" not in world.model.sent() and "asha@example.com" not in world.saved[0]["my_reason"]


@pytest.mark.parametrize("added", [
    "I wanted it simple. That accepts the trade-off of writing more custom code from scratch.",       # a new claim
    "I wanted it simple. It made search 3x faster.",                                                  # a number
    "I did not want it simple.",                                                                      # turned round
    "I wanted it.",                                                                                   # something left out
])
def test_a_rewrite_that_says_more_or_less_keeps_the_learners_own_words(world, added):
    world.model.rewrite = added
    r = post(reason_url(world), {"reason": "I wanted it simple."})
    assert r.status_code == 200 and r.json()["answer"] == "I wanted it simple." and world.saved[0]["answer"] == "I wanted it simple."


def test_a_reason_is_only_for_design_questions_and_a_bad_key_is_not_echoed(world):
    assert post(reason_url(world, world.other_question), {"reason": "It was simple."}).status_code == 409
    assert post(reason_url(world, uuid4()), {"reason": "It was simple."}).status_code == 404
    world.model.script = lambda _s, _u: "auth"
    r = post(reason_url(world), {"reason": "It was simple."})
    assert r.status_code == 401 and "sk-learner-key" not in r.text and world.saved == []
