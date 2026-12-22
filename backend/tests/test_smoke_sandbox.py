"""
test_smoke_sandbox.py - the guards that keep a database smoke script from changing real data (no network).

Why this file exists: a smoke script runs against the real database, so "it cannot keep anything" has to be tested, not assumed: the sandbox
always rolls back, refuses to run when a commit would be real, and the resolver smoke script writes only for the roadmap it created itself.
"""
import asyncio
import inspect
import re

import pytest

from app.db.session import SessionLocal
from scripts import rollback_only as sandbox
from scripts import smoke_resolver_db as smoke


class Result:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value


class Transaction:
    def __init__(self):
        self.is_active, self.rolled_back = True, False

    async def rollback(self):
        self.is_active, self.rolled_back = False, True


class Connection:
    def __init__(self):
        self.transaction, self.number = Transaction(), "100"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def begin(self):
        return self.transaction

    async def execute(self, _query):
        return Result(self.number)


class Engine:
    def __init__(self):
        self.connection = Connection()

    def connect(self):
        return self.connection


def fake_sessions(monkeypatch, commit_is_real: bool):
    class Session:
        def __init__(self, bind, **_):
            self.conn = bind

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, query):
            return await self.conn.execute(query)

        async def commit(self):
            if commit_is_real:
                self.conn.number = "101"                          # the next statement runs in a new transaction

    monkeypatch.setattr(sandbox, "AsyncSession", Session)


def test_sandbox_rolls_back_even_after_an_error_and_blocks_the_app_factory(monkeypatch):
    fake_sessions(monkeypatch, commit_is_real=False)
    engine, bind, made = Engine(), SessionLocal.kw.get("bind"), []

    async def run():
        async with sandbox.rollback_only(engine) as factory:
            assert SessionLocal.kw.get("bind") is None            # nothing can go around the sandbox
            made.append(factory)
            raise ValueError("the script broke")

    with pytest.raises(ValueError):
        asyncio.run(run())
    factory = made[0]
    assert engine.connection.transaction.rolled_back and SessionLocal.kw.get("bind") is bind
    with pytest.raises(sandbox.SandboxRefused):
        factory()                                                 # a session made now would commit for real


def test_sandbox_refuses_when_a_commit_would_be_real(monkeypatch):
    fake_sessions(monkeypatch, commit_is_real=True)
    engine, ran = Engine(), []

    async def run():
        async with sandbox.rollback_only(engine):
            ran.append(True)

    with pytest.raises(sandbox.SandboxRefused):
        asyncio.run(run())
    assert not ran and engine.connection.transaction.rolled_back


@pytest.mark.parametrize("call", [
    lambda s: s.save_segments("another-roadmap", "c", []),
    lambda s: s.save_candidates("another-roadmap", "c", []),
    lambda s: s.save_fallback("another-roadmap", "c", []),
])
def test_resolver_smoke_store_writes_only_its_own_roadmap(call):
    def no_session():
        raise AssertionError("the database must not be reached")
    with pytest.raises(RuntimeError, match="did not create"):
        asyncio.run(call(smoke.OwnRowsStore(no_session, "own-roadmap", "SMOKE")))


def test_resolver_smoke_script_names_no_real_roadmap_and_runs_only_in_the_sandbox():
    source = inspect.getsource(smoke)
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", source)     # no hard-coded roadmap
    assert not re.search(r"\b(delete from|update \w+ set)\b", source, re.IGNORECASE)                    # nothing to tidy: rollback only
    assert "SessionLocal" not in source and "rollback_only(engine)" in source
