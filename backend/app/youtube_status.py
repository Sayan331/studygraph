import asyncio
import time
from datetime import datetime, timezone

from app.algorithms.yt_refresh import age_days
from app.db import youtube_refresh_repo as store
from app.db.session import SessionLocal

CACHE_SECONDS = 300
TIMEOUT_SECONDS = 2
Facts = tuple[datetime | None, datetime | None]

_cached: tuple[float, Facts] | None = None


def forget() -> None:
    global _cached
    _cached = None


async def _read() -> Facts:
    async with SessionLocal() as session:
        return await store.health_facts(session)


async def status() -> dict[str, str | int | None]:
    global _cached
    if _cached is None or time.monotonic() - _cached[0] > CACHE_SECONDS:
        try:
            facts = await asyncio.wait_for(_read(), TIMEOUT_SECONDS)
        except Exception:
            facts = (None, None)
        _cached = (time.monotonic(), facts)
    last, oldest = _cached[1]
    return {"youtube_last_refresh": last.astimezone(timezone.utc).isoformat(timespec="seconds") if last else None,
            "youtube_oldest_days": age_days(oldest, datetime.now(timezone.utc))}
