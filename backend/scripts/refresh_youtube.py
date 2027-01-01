"""Refresh everything stored from the YouTube Data API.

    python -m scripts.refresh_youtube              dry run: counts and quota cost; asks YouTube nothing and changes nothing
    python -m scripts.refresh_youtube --write      refresh what is older than the limit (needs migration 015)

    --all               with either: every stored item, whatever its age
    --older-than DAYS   with either: another age than youtube.refresh_after_days in config/limits.yaml
    --allow-many-gone   go on when more than half of a batch has disappeared

Exit code: 0 finished, 1 stopped early (the next run continues), 2 refused (nothing was done).
"""
import argparse
import asyncio
import logging
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.algorithms.yt_refresh import age_days
from app.db import youtube_refresh_repo as store
from app.ingestion.ledger import DbLedger, cap_for
from app.ingestion.youtube import YouTubeClient
from app.limits import get_limits
from app.pipeline.youtube_refresh import Lookup, Plan, make_plan, refresh
from app.settings import get_settings

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def describe_database(url: URL) -> str:
    where = "LOCAL" if url.host in LOCAL_HOSTS else "REMOTE"
    return f"Database ({where}): host={url.host} port={url.port or 5432} database={url.database} user={url.username}"


def render_plan(plan: Plan, *, units_today: int, unit_cap: int, ready: bool, now: datetime) -> str:
    oldest = age_days(plan.oldest_at, now)
    out = [f"Stored videos: {plan.videos}, due: {len(plan.due_videos)}",
           f"Stored channels: {plan.channels}, due: {len(plan.due_channels)}",
           f"Oldest stored item: {'none' if oldest is None else f'{oldest} days'}" + ("" if ready else " (counted from when it was first stored)"),
           "", "Rows holding a due video:"]
    out += [f"  {count:6}  {label}" for label, count in plan.places.items()]
    out += ["", f"Quota: {plan.units} YouTube units (1 per 50 items). Used today {units_today} of {unit_cap}.",
            "A video that looks gone is asked for once more: at most 1 extra unit per 50."]
    if not ready:
        out += ["", "Migration 015 has not run: --write will refuse until it has."]
    return "\n".join(out)


async def run(args: argparse.Namespace, engine: AsyncEngine, youtube: Lookup | None = None) -> int:
    limits = get_limits()
    older_than = timedelta(days=limits.youtube.refresh_after_days if args.older_than is None else args.older_than)
    print(describe_database(engine.url))
    print("Mode: WRITE" if args.write else "Mode: DRY RUN (nothing is changed; add --write to refresh)")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)

    if not args.write:
        async with sessions() as session, session.begin():
            await session.execute(text("set transaction read only"))
            plan = await make_plan(session, older_than=older_than, everything=args.all, now=now)
            ready = await store.is_ready(session)
            used = int((await session.execute(
                text("select coalesce(sum(amount), 0) from api_usage where service = 'youtube_units' and day = current_date"))).scalar())
        print(render_plan(plan, units_today=used, unit_cap=cap_for("youtube_units", limits)[0], ready=ready, now=now))
        return 0

    async with sessions() as session:
        if not await store.is_ready(session):
            print("REFUSED: migration 015 has not run on this database, so nothing was done.")
            return 2
    own = youtube is None
    if own:
        key = get_settings().youtube_api_key
        if not key:
            print("REFUSED: YOUTUBE_API_KEY is not set, so nothing was done.")
            return 2
        youtube = YouTubeClient(key, DbLedger(sessions))
    try:
        outcome = await refresh(sessions, youtube, older_than=older_than, everything=args.all,
                                allow_many_gone=args.allow_many_gone, now=now)
    finally:
        if own:
            await youtube.aclose()
    for name, value in sorted(outcome.counts.items()):
        print(f"  {name}: {value}")
    oldest = age_days(outcome.oldest_at, datetime.now(timezone.utc))
    print(f"Oldest stored item now: {'none' if oldest is None else f'{oldest} days'}")
    if outcome.status == "done":
        print("Finished.")
        return 0
    print(f"STOPPED EARLY: {outcome.reason}\nWhat was already refreshed is kept. The next run continues with the rest.")
    return 1


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m scripts.refresh_youtube", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--older-than", type=int, default=None, metavar="DAYS")
    parser.add_argument("--allow-many-gone", action="store_true")
    return parser.parse_args(argv)


async def main(argv: list[str]) -> int:
    args = parse(argv)
    from app.db.session import engine

    try:
        return await run(args, engine)
    except Exception as exc:
        print(f"It could not finish ({type(exc).__name__}).")
        return 1
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    sys.exit(asyncio.run(main(sys.argv[1:])))
