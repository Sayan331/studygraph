import json
from collections import Counter, defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.channel_scout import catalog_text
from app.algorithms import yt_refresh as rules
from app.db import core_repo
from app.schemas.resources import ChannelInfo, VideoMeta

Key = tuple[str, str]

_ITEMS = "jsonb_array_elements(p.segments || p.chosen_segments) e"

_VIDEOS_SEEN = f"""
select id, min(seen) as seen from (
    select youtube_id as id, created_at as seen from resources where youtube_id is not null
    union all
    select e->>'youtube_id', coalesce(p.built_at, r.created_at)
      from path_steps p join roadmaps r on r.id = p.roadmap_id cross join lateral {_ITEMS}
     where e->>'youtube_id' is not null
    union all
    select k, v.created_at from roadmap_versions v cross join lateral jsonb_object_keys(v.file->'videos') k
    union all
    select k, least(f.created_at, coalesce((f.map->'core'->'origin'->>'made_on')::timestamptz, f.created_at))
      from field_maps f cross join lateral jsonb_object_keys(f.map->'core'->'videos') k where f.map->>'kind' = 'core'
) x group by id"""


@dataclass(frozen=True)
class Item:
    kind: str
    item_id: str
    first_seen: datetime
    checked_at: datetime | None

    @property
    def known_since(self) -> datetime:
        return self.checked_at or self.first_seen


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


async def is_ready(session: AsyncSession) -> bool:
    return bool((await session.execute(text("select to_regclass('youtube_items') is not null"))).scalar())


async def inventory(session: AsyncSession) -> list[Item]:
    checked: dict[Key, datetime] = {}
    if await is_ready(session):
        for kind, item_id, when in await session.execute(text("select kind, item_id, checked_at from youtube_items")):
            checked[(kind, item_id)] = when
    videos = (await session.execute(text(_VIDEOS_SEEN))).all()
    channels = (await session.execute(text("select channel_id, coalesce(fetched_at, now()) from channels"))).all()
    return [Item(kind, item_id, seen, checked.get((kind, item_id)))
            for kind, rows in (("video", videos), ("channel", channels)) for item_id, seen in rows]


_PLACES = {
    "resources rows (title, channel, length, description, chapters, caption flag, meta_embedding)":
        "select count(*) from resources where youtube_id = any(:ids)",
    "transcript_chunks rows made from chapter titles":
        "select count(*) from transcript_chunks c join resources r on r.id = c.resource_id "
        "where r.transcript_source = 'chapters' and r.youtube_id = any(:ids)",
    "concept_candidates rows (signals.duration_s: cached search results)":
        "select count(*) from concept_candidates c join resources r on r.id = c.resource_id where r.youtube_id = any(:ids)",
    "path_steps rows with a video in segments (ids and times)":
        "select count(*) from path_steps p where exists (select 1 from jsonb_array_elements(p.segments) e "
        "where e->>'youtube_id' = any(:ids))",
    "path_steps rows with copied title, channel and length in chosen_segments":
        "select count(*) from path_steps p where exists (select 1 from jsonb_array_elements(p.chosen_segments) e "
        "where e->>'kind' = 'curated_video' and e->>'youtube_id' = any(:ids))",
    "roadmap_versions rows (saved file: video titles, channels, lengths)":
        "select count(*) from roadmap_versions where jsonb_exists_any(file->'videos', cast(:ids as text[]))",
    "field_maps subject cores (video titles, channels, lengths)":
        "select count(*) from field_maps where map->>'kind' = 'core' and jsonb_exists_any(map->'core'->'videos', cast(:ids as text[]))",
    "jobs rows with video ratings (ids only; touched only for a gone video)":
        "select count(*) from jobs j where exists (select 1 from jsonb_each(j.counts) x where starts_with(x.key, 'rating_module:') "
        "and jsonb_exists_any(x.value->'videos', cast(:ids as text[])))",
}


async def places(session: AsyncSession, video_ids: list[str]) -> dict[str, int]:
    return {label: int((await session.execute(text(sql), {"ids": video_ids})).scalar()) for label, sql in _PLACES.items()}


_RESOURCES = """select id, youtube_id, title, coalesce(channel_id, '') as channel_id, coalesce(channel_title, '') as channel_title,
                      duration_s, coalesce(description, '') as description, chapters, has_captions, transcript_source
               from resources where youtube_id = any(:ids) order by youtube_id"""


async def _apply_resources(session: AsyncSession, fresh: Mapping[str, VideoMeta], gone: list[str], out: Counter) -> None:
    rows = (await session.execute(text(f"{_RESOURCES} for update"), {"ids": list(fresh)})).mappings().all()
    for row in rows:
        video = fresh[row["youtube_id"]]
        old_chapters = _json(row["chapters"]) or []
        new, changed = rules.resource_update(row, old_chapters, video)
        if not changed:
            continue
        chapters = [c.model_dump() for c in video.chapters]
        chapters_changed = "chapters" in changed
        old_video = VideoMeta(youtube_id=video.youtube_id, title=row["title"], description=row["description"],
                              channel_id=row["channel_id"], duration_s=row["duration_s"] or 0, chapters=old_chapters)
        new_video = old_video.model_copy(update={"title": new["title"], "description": video.description, "chapters": video.chapters})
        stale_vector = catalog_text(old_video) != catalog_text(new_video)
        await session.execute(
            text("""update resources set title = :title, channel_id = :channel_id, channel_title = :channel_title,
                           duration_s = :duration_s, description = :description, has_captions = :has_captions,
                           chapters = cast(:chapters as jsonb),
                           meta_embedding = case when cast(:stale as boolean) then null else meta_embedding end
                    where id = :id"""),
            {**new, "chapters": _dump(chapters), "stale": stale_vector, "id": row["id"]})
        out["videos_changed"] += 1
        if chapters_changed and row["transcript_source"] == "chapters":
            await session.execute(text("delete from transcript_chunks where resource_id = :id"), {"id": row["id"]})
            await session.execute(
                text("update resources set has_transcript = false, transcript_source = 'none', raw_segments = null where id = :id"),
                {"id": row["id"]})
            out["chapter_videos_reset"] += 1
        if not new["duration_s"]:
            continue
        await session.execute(
            text("""update concept_candidates set signals = jsonb_set(signals, '{duration_s}', to_jsonb(cast(:d as int)))
                    where resource_id = :id and jsonb_exists(signals, 'duration_s') and (signals->>'duration_s')::int <> :d"""),
            {"id": row["id"], "d": new["duration_s"]})
    if gone:
        result = await session.execute(text("delete from resources where youtube_id = any(:ids)"), {"ids": gone})
        out["resources_removed"] += result.rowcount


async def _apply_path_steps(session: AsyncSession, fresh: Mapping[str, VideoMeta], gone: Collection[str], ids: list[str],
                            out: Counter) -> None:
    rows = (await session.execute(
        text(f"""select p.id, p.segments, p.chosen_segments, p.gap from path_steps p
                 where exists (select 1 from {_ITEMS} where e->>'youtube_id' = any(:ids))
                 order by p.id for update"""), {"ids": ids})).mappings().all()
    for row in rows:
        segments, chosen = _json(row["segments"]), _json(row["chosen_segments"])
        lost = any(i.get("youtube_id") in gone for i in segments + chosen)
        new_segments = rules.rewrite_candidates(segments, gone)
        new_chosen = rules.rewrite_shown(chosen, fresh, gone)
        if new_segments is None and new_chosen is None:
            continue
        segments = segments if new_segments is None else new_segments
        chosen = chosen if new_chosen is None else new_chosen
        gap = not rules.has_video(chosen or segments) if lost else row["gap"]
        await session.execute(
            text("""update path_steps set segments = cast(:s as jsonb), chosen_segments = cast(:c as jsonb), gap = :gap
                    where id = :id"""), {"s": _dump(segments), "c": _dump(chosen), "gap": gap, "id": row["id"]})
        out["path_step_updates"] += 1


async def _apply_versions(session: AsyncSession, fresh: Mapping[str, VideoMeta], gone: Collection[str], ids: list[str],
                          out: Counter) -> None:
    rows = (await session.execute(
        text("""select roadmap_id, version, file from roadmap_versions where jsonb_exists_any(file->'videos', cast(:ids as text[]))
                order by roadmap_id, version for update"""), {"ids": ids})).mappings().all()
    for row in rows:
        new = rules.rewrite_version(_json(row["file"]), fresh, gone)
        if new is None:
            continue
        await session.execute(
            text("update roadmap_versions set file = cast(:f as jsonb) where roadmap_id = :r and version = :v"),
            {"f": _dump(new), "r": row["roadmap_id"], "v": row["version"]})
        out["roadmap_version_updates"] += 1


async def _apply_cores(session: AsyncSession, fresh: Mapping[str, VideoMeta], gone: Collection[str], ids: list[str],
                       out: Counter) -> None:
    changed = await core_repo.rewrite_videos(session, ids, lambda stored: rules.rewrite_core(stored, fresh, gone))
    if changed:
        out["core_updates"] += changed


async def _apply_ratings(session: AsyncSession, gone: list[str], out: Counter) -> None:
    if not gone:
        return
    rows = (await session.execute(
        text("""select j.id, j.counts from jobs j
                where exists (select 1 from jsonb_each(j.counts) x where starts_with(x.key, 'rating_module:')
                              and jsonb_exists_any(x.value->'videos', cast(:ids as text[])))
                order by j.id for update"""), {"ids": gone})).mappings().all()
    for row in rows:
        new = rules.rewrite_ratings(_json(row["counts"]), gone)
        if new is not None:
            await session.execute(text("update jobs set counts = cast(:c as jsonb) where id = :id"), {"c": _dump(new), "id": row["id"]})
            out["job_updates"] += 1


async def apply_videos(session: AsyncSession, fresh: Mapping[str, VideoMeta], gone: list[str]) -> Counter:
    out: Counter = Counter(videos_checked=len(fresh) + len(gone), videos_gone=len(gone))
    ids = [*fresh, *gone]
    await _apply_resources(session, fresh, gone, out)
    await _apply_path_steps(session, fresh, set(gone), ids, out)
    await _apply_versions(session, fresh, set(gone), ids, out)
    await _apply_cores(session, fresh, set(gone), ids, out)
    await _apply_ratings(session, gone, out)
    await _mark(session, "video", list(fresh), gone)
    return out


async def apply_channels(session: AsyncSession, fresh: Mapping[str, ChannelInfo], gone: list[str]) -> Counter:
    out: Counter = Counter(channels_checked=len(fresh) + len(gone), channels_gone=len(gone))
    for channel_id, info in fresh.items():
        result = await session.execute(
            text("""update channels set title = :t, uploads_playlist_id = coalesce(:u, uploads_playlist_id)
                    where channel_id = :id and (title <> :t or uploads_playlist_id is distinct from coalesce(:u, uploads_playlist_id))"""),
            {"id": channel_id, "t": info.title, "u": info.uploads_playlist_id})
        out["channels_changed"] += result.rowcount
    if gone:
        await session.execute(text("delete from channels where channel_id = any(:ids)"), {"ids": gone})
    await _mark(session, "channel", list(fresh), gone)
    return out


async def preview_videos(session: AsyncSession, fresh: Mapping[str, VideoMeta],
                         ids: list[str]) -> tuple[dict[str, set[str]], dict[str, str]]:
    changes: defaultdict[str, set[str]] = defaultdict(set)
    titles: dict[str, str] = {}
    for row in (await session.execute(text(_RESOURCES), {"ids": ids})).mappings():
        titles.setdefault(row["youtube_id"], row["title"])
        if row["youtube_id"] in fresh:
            changes[row["youtube_id"]] |= rules.resource_update(row, _json(row["chapters"]) or [], fresh[row["youtube_id"]])[1]
    steps = await session.execute(
        text(f"select p.chosen_segments from path_steps p where exists (select 1 from {_ITEMS} where e->>'youtube_id' = any(:ids))"),
        {"ids": ids})
    for (chosen,) in steps:
        for item in _json(chosen):
            if item.get("kind") != "curated_video":
                continue
            titles.setdefault(item["youtube_id"], item.get("title", ""))
            if item["youtube_id"] in fresh:
                changes[item["youtube_id"]] |= rules.shown_changes(item, fresh[item["youtube_id"]])
    versions = await session.execute(
        text("select file from roadmap_versions where jsonb_exists_any(file->'videos', cast(:ids as text[]))"), {"ids": ids})
    files = [(f.get("videos", {}), f.get("roadmap", {}).get("concepts", [])) for f in (_json(v) for (v,) in versions)]
    files += [(c.get("videos", {}), c.get("concepts", []))
              for c in (m.get("core", {}) for m in await core_repo.maps_with_videos(session, ids))]
    for videos, concepts in files:
        for video_id, known in videos.items():
            titles.setdefault(video_id, known.get("title", ""))
        for video_id, changed in rules.file_changes(videos, concepts, fresh):
            changes[video_id] |= changed
    return {video_id: fields for video_id, fields in changes.items() if fields}, titles


async def preview_channels(session: AsyncSession, fresh: Mapping[str, ChannelInfo],
                           ids: list[str]) -> tuple[dict[str, set[str]], dict[str, str]]:
    changes, titles = {}, {}
    for row in (await session.execute(
            text("select channel_id, title, uploads_playlist_id from channels where channel_id = any(:ids)"), {"ids": ids})).mappings():
        titles[row["channel_id"]] = row["title"]
        info = fresh.get(row["channel_id"])
        if info is None:
            continue
        new = {"title": info.title, "uploads playlist": info.uploads_playlist_id or row["uploads_playlist_id"]}
        changed = rules.differing({"title": row["title"], "uploads playlist": row["uploads_playlist_id"]}, new)
        if changed:
            changes[row["channel_id"]] = changed
    return changes, titles


async def units_used_today(session: AsyncSession) -> int:
    return int((await session.execute(
        text("select coalesce(sum(amount), 0) from api_usage where service = 'youtube_units' and day = current_date"))).scalar())


async def _mark(session: AsyncSession, kind: str, checked: list[str], gone: list[str]) -> None:
    if checked:
        await session.execute(
            text("""insert into youtube_items (kind, item_id, checked_at) values (:k, :i, now())
                    on conflict (kind, item_id) do update set checked_at = excluded.checked_at"""),
            [{"k": kind, "i": item_id} for item_id in checked])
    if gone:
        await session.execute(text("delete from youtube_items where kind = :k and item_id = any(:ids)"), {"k": kind, "ids": gone})


async def start_run(session: AsyncSession) -> UUID:
    await session.execute(text("""update youtube_refresh_runs set status = 'failed', stop_reason = 'it did not finish', finished_at = now()
                                  where status = 'running'"""))
    return (await session.execute(text("insert into youtube_refresh_runs default values returning id"))).scalar()


async def finish_run(session: AsyncSession, run_id: UUID, status: str, reason: str, counts: Mapping[str, int],
                     oldest_at: datetime | None) -> None:
    await session.execute(
        text("""update youtube_refresh_runs set finished_at = now(), status = :s, stop_reason = :r, counts = cast(:c as jsonb),
                       oldest_at = :o where id = :id"""),
        {"s": status, "r": reason[:500], "c": _dump(dict(counts)), "o": oldest_at, "id": run_id})


async def health_facts(session: AsyncSession) -> tuple[datetime | None, datetime | None]:
    if not await is_ready(session):
        return None, None
    last = (await session.execute(text("select max(finished_at) from youtube_refresh_runs where status = 'done'"))).scalar()
    oldest = (await session.execute(
        text("select oldest_at from youtube_refresh_runs where oldest_at is not null order by started_at desc limit 1"))).scalar()
    return last, oldest
