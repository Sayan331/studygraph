"""Shared pytest fixtures."""
import pytest

from app import quota
from app.api import throttle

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


@pytest.fixture
def real_admit(monkeypatch):
    monkeypatch.setattr(quota, "admit", REAL_ADMIT)
