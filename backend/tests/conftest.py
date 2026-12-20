"""
conftest.py - settings shared by every test file.

1. The per-minute rate limits (app/api/throttle.py) count in memory. Without a reset, the hundreds of requests made by the route-matrix tests would add up
   across tests and trip a limit that has nothing to do with what is being tested; so every test starts with empty counters.
2. The per-learner QUOTAS (app/quota.py) read the database. The older route tests use a fake database, so by default `quota.admit` does nothing here.
   That is safe because the rules have their own tests (tests/test_quota.py: the rules as plain functions, and that EVERY work route calls `admit` with
   the right kind) and a live check against the real tables (scripts/smoke_quota_db.py). Tests that need the real `admit` use the `real_admit` fixture.
"""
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
