"""
rollback_only.py - a database sandbox for smoke scripts: everything happens inside ONE transaction that is always rolled back.

Why this file exists: a smoke script runs the real SQL against the real database. Tidying up afterwards with delete or update statements is not
safe, because the tidying can destroy data that was there before the script ran. Here nothing is ever committed, so there is nothing to tidy.
- `rollback_only()` opens one connection and one outer transaction and yields a session factory bound to it. Code under test may commit as
  usual: each commit only releases a SAVEPOINT inside the outer transaction.
- It refuses to run unless that really holds: after a commit through the factory, the database must still report the SAME transaction number.
- The factory refuses to hand out a session once the outer transaction has ended (such a session would commit for real).
- While the sandbox is open the app's own `SessionLocal` has no connection, so no code can reach the database around the sandbox through it.
"""
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db.session import SessionLocal

TRANSACTION_NUMBER = text("select pg_current_xact_id()::text")


class SandboxRefused(RuntimeError):
    """The writes could not be guaranteed to be rolled back, so nothing may run."""


@asynccontextmanager
async def rollback_only(engine: AsyncEngine) -> AsyncIterator[Callable[[], AsyncSession]]:
    async with engine.connect() as conn:
        outer = await conn.begin()
        app_bind = SessionLocal.kw.get("bind")

        def factory() -> AsyncSession:
            if not outer.is_active:
                raise SandboxRefused("The sandbox transaction has ended: a new session would write for real.")
            return AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)

        try:
            SessionLocal.configure(bind=None)
            number = (await conn.execute(TRANSACTION_NUMBER)).scalar()
            async with factory() as session:
                await session.execute(TRANSACTION_NUMBER)
                await session.commit()                                  # must only release a savepoint
            async with factory() as session:
                after_commit = (await session.execute(TRANSACTION_NUMBER)).scalar()
            if after_commit != number or not outer.is_active:
                raise SandboxRefused("A commit inside the sandbox ended the transaction: refusing to run.")
            yield factory
        finally:
            SessionLocal.configure(bind=app_bind)
            if outer.is_active:
                await outer.rollback()
