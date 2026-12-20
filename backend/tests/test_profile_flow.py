"""
test_profile_flow.py - the two-step intake (owner decision 2, 20 Dec 2026, replaces 's POST /roadmaps/{id}/answers).

Step 1: POST /roadmaps/profile (intake + BYOK headers) runs only the profiler's first pass and returns the follow-up questions.
It stores NOTHING: no roadmap or job exists until the learner confirms.
Step 2: POST /roadmaps with the answers inside the body starts the job; the profiler's second pass reads them.
"""
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps, roadmaps
from app.auth import AuthUser
from app.db.session import get_session
from app.llm.gateway import LLMError
from app.schemas.profile import Intake, ProfilerAnswer, ProfilerQuestions

KEY = "sk-secret-123"
HEADERS = {"X-LLM-Key": KEY, "X-LLM-Provider": "gemini"}


class Result:
    def __init__(self, value):
        self.value = value


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(roadmaps.router)

    class FakeSession:
        @asynccontextmanager
        async def begin(self):
            yield

    async def fake_session():
        yield FakeSession()

    async def fake_user():
        return "user-1"

    app.dependency_overrides[get_session] = fake_session
    async def fake_auth_user():
        return AuthUser(id="user-1", dev=True)                      # counts as invited: who may do what is tested in test_route_access.py

    app.dependency_overrides[deps.current_user_id] = fake_user
    app.dependency_overrides[deps.optional_auth_user] = fake_auth_user
    state = type("S", (), {"created": [], "tasks": [], "asked": [], "questions": ["Do you know Python?"], "error": None})()

    async def create(session, user_id, intake):
        state.created.append(intake)
        return uuid4(), uuid4()

    async def task(**kwargs):
        state.tasks.append(kwargs)

    async def ask(intake, *, provider, api_key):
        state.asked.append((intake, provider, api_key))
        if state.error:
            raise state.error
        return Result(ProfilerQuestions(questions=state.questions))

    monkeypatch.setattr(roadmaps.repo, "create_roadmap_and_job", create)
    monkeypatch.setattr(roadmaps, "run_generate_job", task)
    monkeypatch.setattr(roadmaps.profiler, "ask_questions", ask)
    return TestClient(app), state


def test_profile_returns_the_questions_and_creates_nothing(api):
    client, state = api
    r = client.post("/roadmaps/profile", json={"topics": ["RAG"]}, headers=HEADERS)
    assert r.status_code == 200 and r.json() == {"questions": ["Do you know Python?"]}
    assert KEY not in r.text and state.created == [] and state.tasks == []
    assert state.asked[0][1:] == ("gemini", KEY)


def test_a_clear_intake_gets_an_empty_list(api):
    client, state = api
    state.questions = []
    assert client.post("/roadmaps/profile", json={"topics": ["RAG"], "background": "ML engineer, 3 years"}, headers=HEADERS).json() == {"questions": []}


def test_profile_rejects_a_missing_key_an_unknown_provider_and_an_empty_topic_list(api):
    client, state = api
    assert client.post("/roadmaps/profile", json={"topics": ["RAG"]}).status_code == 422
    assert client.post("/roadmaps/profile", json={"topics": ["RAG"]}, headers={**HEADERS, "X-LLM-Provider": "nope"}).status_code == 400
    r = client.post("/roadmaps/profile", json={"topics": []}, headers=HEADERS)
    assert r.status_code == 422 and KEY not in r.text and state.asked == []


def test_a_provider_failure_is_a_400_with_a_safe_message_and_a_quota_one_is_429(api):
    client, state = api
    state.error = LLMError(f"bad key {KEY}", "auth")
    r = client.post("/roadmaps/profile", json={"topics": ["RAG"]}, headers=HEADERS)
    assert r.status_code == 400 and KEY not in r.text
    state.error = LLMError("limit", "quota_exhausted")
    assert client.post("/roadmaps/profile", json={"topics": ["RAG"]}, headers=HEADERS).status_code == 429


def test_answers_in_the_create_body_reach_the_job(api):
    client, state = api
    body = {"topics": ["RAG"], "answers": [{"question": "Do you know Python?", "answer": "Yes"}]}
    assert client.post("/roadmaps", json=body, headers=HEADERS).status_code == 202
    assert state.tasks[0]["intake"].answers == [ProfilerAnswer(question="Do you know Python?", answer="Yes")]


def test_answers_are_optional_and_limited():
    assert Intake(topics=["RAG"]).answers == []
    with pytest.raises(ValueError):
        Intake(topics=["RAG"], answers=[ProfilerAnswer(question="q", answer="a")] * 5)             # at most 4, like the questions
    with pytest.raises(ValueError):
        ProfilerAnswer(question="q", answer="x" * 1001)
