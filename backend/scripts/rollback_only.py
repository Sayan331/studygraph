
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
                await session.commit()
            async with factory() as session:
                after_commit = (await session.execute(TRANSACTION_NUMBER)).scalar()
            if after_commit != number or not outer.is_active:
                raise SandboxRefused("A commit inside the sandbox ended the transaction: refusing to run.")
            yield factory
        finally:
            SessionLocal.configure(bind=app_bind)
            if outer.is_active:
                await outer.rollback()
