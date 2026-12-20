"""
conftest.py - settings shared by every test file.

The per-minute rate limits (app/api/throttle.py) count in memory. Without a reset, the hundreds of requests made by the route-matrix tests would add up
across tests and trip a limit that has nothing to do with what is being tested; so every test starts with empty counters.
"""
import pytest

from app.api import throttle


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    throttle.reset_registry()
    yield
    throttle.reset_registry()
