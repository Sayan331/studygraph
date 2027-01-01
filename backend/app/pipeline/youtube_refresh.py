import logging
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms import yt_refresh as rules
from app.db import youtube_refresh_repo as store
from app.ingestion.ledger import BudgetExceeded
from app.ingestion.youtube import YouTubeError, parse_video
from app.schemas.resources import ChannelInfo

log = logging.getLogger("studygraph.youtube")

VIDEO_PARTS = "snippet,contentDetails,status"
CHANNEL_PARTS = "snippet,contentDetails"

Sessions = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class Lookup(Protocol):
    async def lookup(self, resource: str, ids: list[str], parts: str) -> list[dict]: ...


class Suspicious(Exception):
    pass


@dataclass
class Plan:
    videos: int = 0
    channels: int = 0
    due_videos: list[str] = field(default_factory=list)
    due_channels: list[str] = field(default_factory=list)
    oldest_at: datetime | None = None
    places: dict[str, int] = field(default_factory=dict)

    @property
    def units(self) -> int:
        return rules.quota_units(len(self.due_videos), len(self.due_channels))


@dataclass
class Outcome:
    status: str
    reason: str
    counts: Counter
    oldest_at: datetime | None


def _due(items: list[store.Item], kind: str, older_than: timedelta, everything: bool, now: datetime) -> list[str]:
    due = [i for i in items if i.kind == kind and
           (everything or (kind == "channel" and i.checked_at is None) or now - i.known_since >= older_than)]
    return [i.item_id for i in sorted(due, key=lambda i: (i.known_since, i.item_id))]


def _oldest(items: list[store.Item]) -> datetime | None:
    return min((i.known_since for i in items), default=None)


async def make_plan(session: AsyncSession, *, older_than: timedelta, everything: bool = False,
                    now: datetime | None = None) -> Plan:
    now = now or datetime.now(timezone.utc)
    items = await store.inventory(session)
    due_videos = _due(items, "video", older_than, everything, now)
    return Plan(videos=sum(i.kind == "video" for i in items), channels=sum(i.kind == "channel" for i in items),
                due_videos=due_videos, due_channels=_due(items, "channel", older_than, everything, now),
                oldest_at=_oldest(items), places=await store.places(session, due_videos))


async def _ask(youtube: Lookup, resource: str, ids: list[str], parts: str) -> dict[str, dict]:
    found = {item["id"]: item for item in await youtube.lookup(resource, ids, parts) if item.get("id") in ids}
    missing = [i for i in ids if i not in found]
    if missing:
        found |= {item["id"]: item for item in await youtube.lookup(resource, missing, parts) if item.get("id") in missing}
    return found


def _channel(item: dict) -> ChannelInfo:
    uploads = item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
    return ChannelInfo(channel_id=item["id"], title=item["snippet"]["title"], uploads_playlist_id=uploads)


def _read(found: dict[str, dict], parse, counts: Counter, unreadable: str) -> dict:
    out = {}
    for item_id, item in found.items():
        try:
            if "snippet" not in item:
                raise ValueError("no snippet")
            out[item_id] = parse(item)
        except (KeyError, ValueError):
            counts[unreadable] += 1
            log.warning("YouTube's answer for %s could not be read; it is left as it was and asked again next time", item_id)
    return out


async def _refresh_videos(sessions: Sessions, youtube: Lookup, ids: list[str], counts: Counter, allow_many_gone: bool) -> None:
    for batch in rules.batches(ids):
        found = await _ask(youtube, "video", batch, VIDEO_PARTS)
        gone = [i for i in batch if i not in found or rules.is_unavailable(found[i])]
        if rules.too_many_gone(len(batch), len(gone)) and not allow_many_gone:
            raise Suspicious(f"{len(gone)} of {len(batch)} videos came back as gone, which is unusual. Nothing of this batch was changed. "
                             "Check a few of them by hand, then run again with --allow-many-gone.")
        fresh = _read({i: found[i] for i in batch if i not in gone}, parse_video, counts, "videos_unreadable")
        async with sessions() as session, session.begin():
            await session.execute(text("set local lock_timeout = '5s'"))
            done = await store.apply_videos(session, fresh, gone)
        counts.update(done)
        for video_id in gone:
            log.info("video no longer available, its stored data was removed: %s", video_id)
        log.info("videos checked: %d of %d", counts["videos_checked"], len(ids))


async def _refresh_channels(sessions: Sessions, youtube: Lookup, ids: list[str], counts: Counter) -> None:
    for batch in rules.batches(ids):
        found = await _ask(youtube, "channel", batch, CHANNEL_PARTS)
        gone = [i for i in batch if i not in found]
        fresh = _read(found, _channel, counts, "channels_unreadable")
        async with sessions() as session, session.begin():
            await session.execute(text("set local lock_timeout = '5s'"))
            done = await store.apply_channels(session, fresh, gone)
        counts.update(done)
        for channel_id in gone:
            log.info("channel no longer available, its stored data was removed: %s", channel_id)


@dataclass
class Answers:
    videos: dict = field(default_factory=dict)
    gone: dict[str, str] = field(default_factory=dict)
    channels: dict = field(default_factory=dict)
    gone_channels: list[str] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)
    failed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    units: int = 0


class _Counted:
    def __init__(self, inner: Lookup, out: Answers) -> None:
        self.inner, self.out = inner, out

    async def lookup(self, resource: str, ids: list[str], parts: str) -> list[dict]:
        try:
            found = await self.inner.lookup(resource, ids, parts)
        except YouTubeError:
            self.out.units += 1
            raise
        self.out.units += 1
        return found


async def _try(youtube: Lookup, resource: str, batch: list[str], parts: str, out: Answers) -> dict[str, dict] | None:
    try:
        return await _ask(youtube, resource, batch, parts)
    except YouTubeError as exc:
        out.failed.append(f"{len(batch)} {resource}s starting at {batch[0]}: {exc}")
        return None


async def ask_only(youtube: Lookup, video_ids: list[str], channel_ids: list[str]) -> Answers:
    out = Answers()
    counted = _Counted(youtube, out)
    try:
        for batch in rules.batches(video_ids):
            found = await _try(counted, "video", batch, VIDEO_PARTS, out)
            if found is None:
                continue
            gone = {i: rules.gone_reason(found.get(i)) for i in batch if i not in found or rules.is_unavailable(found[i])}
            if rules.too_many_gone(len(batch), len(gone)):
                out.warnings.append(f"{len(gone)} of the {len(batch)} videos starting at {batch[0]} look gone, which is unusual. "
                                    "--write would stop there unless --allow-many-gone is given.")
            out.gone |= gone
            out.videos |= _read({i: found[i] for i in batch if i not in gone}, parse_video, out.counts, "videos_unreadable")
        for batch in rules.batches(channel_ids):
            found = await _try(counted, "channel", batch, CHANNEL_PARTS, out)
            if found is None:
                continue
            out.gone_channels += [i for i in batch if i not in found]
            out.channels |= _read(found, _channel, out.counts, "channels_unreadable")
    except BudgetExceeded as exc:
        out.failed.append(str(exc))
    return out


async def refresh(sessions: Sessions, youtube: Lookup, *, older_than: timedelta, everything: bool = False,
                  allow_many_gone: bool = False, now: datetime | None = None) -> Outcome:
    async with sessions() as session, session.begin():
        run_id = await store.start_run(session)
    counts: Counter = Counter()
    status, reason = "done", ""
    try:
        async with sessions() as session:
            plan = await make_plan(session, older_than=older_than, everything=everything, now=now)
        counts.update(videos_due=len(plan.due_videos), channels_due=len(plan.due_channels))
        await _refresh_videos(sessions, youtube, plan.due_videos, counts, allow_many_gone)
        await _refresh_channels(sessions, youtube, plan.due_channels, counts)
    except (YouTubeError, BudgetExceeded, Suspicious) as exc:
        status, reason = "stopped", str(exc)
    except Exception as exc:
        status, reason = "failed", type(exc).__name__
        log.exception("the refresh failed")
    async with sessions() as session:
        oldest = _oldest(await store.inventory(session))
    async with sessions() as session, session.begin():
        await store.finish_run(session, run_id, status, reason, counts, oldest)
    log.info("refresh %s%s %s", status, f": {reason}" if reason else "", dict(counts))
    return Outcome(status, reason, counts, oldest)
