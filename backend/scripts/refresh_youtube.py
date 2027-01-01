"""Refresh everything stored from the YouTube Data API.

    python -m scripts.refresh_youtube              dry run: counts and quota cost; asks YouTube nothing and changes nothing
    python -m scripts.refresh_youtube --check      ask YouTube and report what --write would change; writes nothing (uses quota)
    python -m scripts.refresh_youtube --write      refresh what is older than the limit (needs migration 015)

    --all               with any of them: every stored item, whatever its age
    --older-than DAYS   with any of them: another age than youtube.refresh_after_days in config/limits.yaml
    --allow-many-gone   with --write: go on when more than half of a batch has disappeared

Exit code: 0 finished, 1 stopped early or a request failed, 2 refused (nothing was done).
"""
import argparse
import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.algorithms.yt_refresh import age_days
from app.db import youtube_refresh_repo as store
from app.ingestion.ledger import DbLedger, MemoryLedger, cap_for
from app.ingestion.youtube import YouTubeClient
from app.limits import Limits, get_limits
from app.pipeline.youtube_refresh import Answers, Lookup, Plan, ask_only, make_plan, refresh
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


def _by_field(changes: dict[str, set[str]]) -> list[str]:
    by_field: dict[str, list[str]] = {}
    for item_id, fields in sorted(changes.items()):
        for name in fields:
            by_field.setdefault(name, []).append(item_id)
    return [f"  {len(ids):6}  {name:24} e.g. {', '.join(ids[:3])}" for name, ids in sorted(by_field.items())] or ["  none"]


def render_check(plan: Plan, answers: Answers, videos: tuple[dict, dict], channels: tuple[dict, dict], *,
                 units_today: int, unit_cap: int) -> str:
    changes, titles = videos
    asked, unreadable = len(plan.due_videos), answers.counts["videos_unreadable"]
    out = [f"Videos asked about: {asked} of {plan.videos} stored",
           f"  found: {len(answers.videos)}",
           f"  gone or private: {len(answers.gone)}",
           f"  answer could not be read: {unreadable}",
           f"  not checked (request failed): {asked - len(answers.videos) - len(answers.gone) - unreadable}",
           "", "Gone or private (--write would remove their stored data):"]
    out += [f"  {video_id}  {reason}  |  {titles.get(video_id) or '(no title stored)'}"
            for video_id, reason in sorted(answers.gone.items())] or ["  none"]
    out += ["", f"Fields that would change, by number of videos ({len(changes)} videos would change):", *_by_field(changes)]
    channel_changes, channel_titles = channels
    out += ["", f"Channels asked about: {len(plan.due_channels)} of {plan.channels} stored, found: {len(answers.channels)}, "
                f"gone: {len(answers.gone_channels)}"]
    out += [f"  gone: {channel_id}  |  {channel_titles.get(channel_id, '')}" for channel_id in sorted(answers.gone_channels)]
    out += ["Channel fields that would change:", *_by_field(channel_changes)]
    out += ["", f"Failed requests: {len(answers.failed)}"] + [f"  {line}" for line in answers.failed]
    out += [f"WARNING: {line}" for line in answers.warnings]
    out += ["", f"Quota used by this check: {answers.units} YouTube units. The app had counted {units_today} of {unit_cap} today "
                "(the check is not added to that count, as it writes nothing)."]
    return "\n".join(out)


@asynccontextmanager
async def read_only(sessions: async_sessionmaker) -> AsyncIterator[AsyncSession]:
    async with sessions() as session, session.begin():
        await session.execute(text("set transaction read only"))
        yield session


def _client(ledger) -> YouTubeClient | None:
    key = get_settings().youtube_api_key
    if not key:
        print("REFUSED: YOUTUBE_API_KEY is not set, so nothing was done.")
        return None
    return YouTubeClient(key, ledger)


async def check(sessions: async_sessionmaker, youtube: Lookup | None, limits: Limits, **choice) -> int:
    async with read_only(sessions) as session:
        plan = await make_plan(session, **choice)
        used = await store.units_used_today(session)
    own = youtube is None
    if own:
        ledger = MemoryLedger(limits)
        ledger.amounts["youtube_units"] = used
        youtube = _client(ledger)
        if youtube is None:
            return 2
    try:
        answers = await ask_only(youtube, plan.due_videos, plan.due_channels)
    finally:
        if own:
            await youtube.aclose()
    async with read_only(sessions) as session:
        videos = await store.preview_videos(session, answers.videos, [*answers.videos, *answers.gone])
        channels = await store.preview_channels(session, answers.channels, plan.due_channels)
    print(render_check(plan, answers, videos, channels, units_today=used, unit_cap=cap_for("youtube_units", limits)[0]))
    return 1 if answers.failed else 0


async def run(args: argparse.Namespace, engine: AsyncEngine, youtube: Lookup | None = None) -> int:
    limits = get_limits()
    older_than = timedelta(days=limits.youtube.refresh_after_days if args.older_than is None else args.older_than)
    print(describe_database(engine.url))
    print("Mode: WRITE" if args.write else "Mode: CHECK (asks YouTube, writes nothing)" if args.check
          else "Mode: DRY RUN (nothing is changed; add --write to refresh)")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)

    if args.check:
        return await check(sessions, youtube, limits, older_than=older_than, everything=args.all, now=now)

    if not args.write:
        async with read_only(sessions) as session:
            plan = await make_plan(session, older_than=older_than, everything=args.all, now=now)
            ready = await store.is_ready(session)
            used = await store.units_used_today(session)
        print(render_plan(plan, units_today=used, unit_cap=cap_for("youtube_units", limits)[0], ready=ready, now=now))
        return 0

    async with sessions() as session:
        if not await store.is_ready(session):
            print("REFUSED: migration 015 has not run on this database, so nothing was done.")
            return 2
    own = youtube is None
    if own:
        youtube = _client(DbLedger(sessions))
        if youtube is None:
            return 2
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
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
