import pytest

from app import quota, youtube_status
from app.api import throttle
from app.llm import gateway

REAL_ADMIT = quota.admit


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    throttle.reset_registry()
    yield
    throttle.reset_registry()


@pytest.fixture(autouse=True)
def quota_admits_everyone(monkeypatch):
    async def admit_everyone(session, user_id, kind):
        return None
    monkeypatch.setattr(quota, "admit", admit_everyone)


@pytest.fixture(autouse=True)
def health_asks_no_database(monkeypatch):
    async def unknown():
        return None, None
    monkeypatch.setattr(youtube_status, "_read", unknown)
    youtube_status.forget()


@pytest.fixture
def helium(monkeypatch):
    _gemini_strong(monkeypatch, gateway.GEMINI_HELIUM)


@pytest.fixture
def same_tiers(monkeypatch):
    _gemini_strong(monkeypatch, gateway.load_models()["gemini"]["cheap"])


def _gemini_strong(monkeypatch, model):
    config = {k: v for k, v in gateway.load_models()["gemini"].items() if k != "strong_new_planner"}
    monkeypatch.setitem(gateway.load_models(), "gemini", config | {"strong": model})


@pytest.fixture
def real_admit(monkeypatch):
    monkeypatch.setattr(quota, "admit", REAL_ADMIT)
