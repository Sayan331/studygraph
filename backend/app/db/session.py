from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.settings import get_settings

settings = get_settings()

engine = create_async_engine(
    settings.database_url,
    pool_size=5,
    max_overflow=0,
    pool_pre_ping=True,
)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def check_database() -> dict[str, bool]:
    async with engine.connect() as conn:
        alive = (await conn.execute(text("select 1"))).scalar() == 1
        vector = (
            await conn.execute(text("select count(*) from pg_extension where extname = 'vector'"))
        ).scalar() == 1
    return {"database": alive, "pgvector": vector}