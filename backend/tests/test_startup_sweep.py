"""
test_startup_sweep.py - who marks unfinished jobs as interrupted when the API starts.

Why this file exists: a developer's PC and the live server use the same database. If a local start swept too, it would interrupt a learner's running job.
No database is touched: the sweep itself is replaced by a recorder.
"""
import asyncio

import pytest

from app import main
from app.settings import Settings

REQUIRED = {"database_url": "postgresql://u:p@localhost/db", "supabase_url": "https://example.supabase.co"}


def settings_for(**values) -> Settings:
    return Settings(_env_file=None, **REQUIRED, **values)


@pytest.fixture(autouse=True)
def no_settings_from_the_shell(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("SWEEP_INTERRUPTED_JOBS", raising=False)


def sweeps_on_start(monkeypatch, settings: Settings) -> int:
    calls = []

    async def record():
        calls.append(1)

    async def start_and_stop():
        async with main.lifespan(main.app):
            pass

    monkeypatch.setattr(main, "settings", settings)
    monkeypatch.setattr(main, "_mark_interrupted_jobs", record)
    asyncio.run(start_and_stop())
    return len(calls)


def test_a_local_server_does_not_sweep(monkeypatch):
    assert sweeps_on_start(monkeypatch, settings_for(app_env="local")) == 0


def test_the_production_server_sweeps(monkeypatch):
    assert sweeps_on_start(monkeypatch, settings_for(app_env="production")) == 1
    assert sweeps_on_start(monkeypatch, settings_for()) == 1          # APP_ENV missing means production


def test_the_switch_turns_the_sweep_on_locally(monkeypatch):
    assert sweeps_on_start(monkeypatch, settings_for(app_env="local", sweep_interrupted_jobs=True)) == 1


def test_the_switch_is_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("SWEEP_INTERRUPTED_JOBS", "true")
    assert settings_for(app_env="local").sweeps_at_startup
