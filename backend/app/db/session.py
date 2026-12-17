"""
session.py - the connection to Supabase Postgres.

Why this file exists:
- Creates ONE engine (a pool of reusable connections) for the whole app.
- Hands each request its own session (a short conversation with the database) via get_session().
- check_database() lets /health/db prove that the connection and pgvector both work.
"""
from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.settings import get_settings

settings = get_settings()

engine = create_async_engine(
    settings.database_url,
    pool_size=5,         # keep up to 5 connections open; the free pooler allows only a few
    max_overflow=0,      # never open extra ones beyond that
    pool_pre_ping=True,  # test a connection before using it (Supabase closes idle ones)
)

# A factory that makes sessions bound to our engine.
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Give one request a session, and always close it afterwards (even on errors)."""
    async with SessionLocal() as session:
        yield session


async def check_database() -> dict[str, bool]:
    """Run two tiny queries: can we reach Postgres, and is the pgvector extension on?"""
    async with engine.connect() as conn:
        alive = (await conn.execute(text("select 1"))).scalar() == 1
        vector = (
            await conn.execute(text("select count(*) from pg_extension where extname = 'vector'"))
        ).scalar() == 1
    return {"database": alive, "pgvector": vector}