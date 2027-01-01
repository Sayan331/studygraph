import copy
import math
from collections.abc import Collection, Mapping
from datetime import datetime

from app.schemas.path import GONE_KIND
from app.schemas.resources import VideoMeta

BATCH = 50
SUSPICIOUS_FROM = 10
SUSPICIOUS_SHARE = 0.5
_VIDEO_KINDS = ("video", "curated_video")
_FIELD_NAMES = {"channel_title": "channel", "duration_s": "length", "channel_id": "channel id", "has_captions": "captions flag",
                "end_s": "end of a shown stretch"}


def batches(ids: list[str]) -> list[list[str]]:
    return [ids[i:i + BATCH] for i in range(0, len(ids), BATCH)]


def quota_units(videos: int, channels: int) -> int:
    return math.ceil(videos / BATCH) + math.ceil(channels / BATCH)


def age_days(when: datetime | None, now: datetime) -> int | None:
    return None if when is None else max(0, (now - when).days)


def is_unavailable(item: dict) -> bool:
    status = item.get("status", {})
    return status.get("privacyStatus") == "private" or status.get("uploadStatus") in ("deleted", "rejected")


def gone_reason(item: dict | None) -> str:
    if item is None:
        return "not returned (deleted or private)"
    status = item.get("status", {})
    return "private" if status.get("privacyStatus") == "private" else status.get("uploadStatus", "")


def too_many_gone(asked: int, gone: int) -> bool:
    return asked >= SUSPICIOUS_FROM and gone > asked * SUSPICIOUS_SHARE


def merged_facts(video: VideoMeta, old_title: str, old_channel: str, old_duration: int | None) -> dict:
    return {"title": video.title or old_title, "channel": video.channel_title or old_channel,
            "duration_s": video.duration_s or old_duration}


def differing(old: Mapping, new: Mapping) -> set[str]:
    return {_FIELD_NAMES.get(key, key) for key, value in new.items() if old.get(key) != value}


def _chapter_marks(chapters: list[dict]) -> list[tuple]:
    return [(c["title"], c["start_s"]) for c in chapters]


def resource_update(row: Mapping, old_chapters: list[dict], video: VideoMeta) -> tuple[dict, set[str]]:
    facts = merged_facts(video, row["title"], row["channel_title"], row["duration_s"])
    new = {"title": facts["title"], "channel_title": facts["channel"], "duration_s": facts["duration_s"],
           "channel_id": video.channel_id or row["channel_id"], "description": video.description, "has_captions": video.has_captions}
    changed = differing(row, new)
    if _chapter_marks([c.model_dump() for c in video.chapters]) != _chapter_marks(old_chapters):
        changed.add("chapters")
    return new, changed


def _fitted(item: dict, video: VideoMeta) -> dict:
    facts = merged_facts(video, item.get("title", ""), item.get("channel", ""), item.get("duration_s"))
    out = item | facts
    length = facts["duration_s"]
    if length and "end_s" in item:
        end = length if item.get("whole") else min(item["end_s"], length)
        if end > item.get("start_s", 0):
            out["end_s"] = end
    return out


def rewrite_shown(items: list[dict], fresh: Mapping[str, VideoMeta], gone: Collection[str]) -> list[dict] | None:
    kept: list[dict] = []
    markers: list[dict] = []
    marked: set[str] = set()
    for item in items:
        vid = item.get("youtube_id")
        if vid in gone:
            if not item.get("veto_reason") and vid not in marked:
                marked.add(vid)
                markers.append({"kind": GONE_KIND, "role": item.get("role", "primary")})
        elif vid in fresh and item.get("kind") == "curated_video":
            kept.append(_fitted(item, fresh[vid]))
        else:
            kept.append(item)
    if marked:
        videos = [i for i in kept if i.get("kind", "video") in _VIDEO_KINDS and not i.get("veto_reason")]
        if videos and not any(i.get("role", "primary") == "primary" for i in videos):
            kept[kept.index(videos[0])] = videos[0] | {"role": "primary"}
    out = kept + markers
    return None if out == items else out


def has_video(items: list[dict]) -> bool:
    return any(i.get("kind", "video") in _VIDEO_KINDS and not i.get("veto_reason") for i in items)


def rewrite_candidates(items: list[dict], gone: Collection[str]) -> list[dict] | None:
    out = [i for i in items if i.get("youtube_id") not in gone]
    return None if len(out) == len(items) else out


def _rewrite_file(videos: dict, concepts: list[dict], fresh: Mapping[str, VideoMeta], gone: Collection[str]) -> None:
    for vid in list(videos):
        if vid in gone:
            del videos[vid]
        elif vid in fresh:
            known = videos[vid]
            videos[vid] = known | merged_facts(fresh[vid], known.get("title", ""), known.get("channel", ""), known.get("duration_s"))
    for concept in concepts:
        if "resources" in concept:
            concept["resources"] = [_renamed(r, fresh) for r in concept["resources"]
                                    if not (r.get("type") == "video" and r.get("youtube_id") in gone)]


def _renamed(resource: dict, fresh: Mapping[str, VideoMeta]) -> dict:
    video = fresh.get(resource.get("youtube_id", "")) if resource.get("type") == "video" else None
    if video is None:
        return resource
    return resource | {"title": video.title[:200] or resource.get("title", ""),
                       "channel": video.channel_title[:100] or resource.get("channel", "")}


def shown_changes(item: dict, video: VideoMeta) -> set[str]:
    return differing(item, _fitted(item, video))


def file_changes(videos: dict, concepts: list[dict], fresh: Mapping[str, VideoMeta]) -> list[tuple[str, set[str]]]:
    out = [(vid, differing(known, known | merged_facts(fresh[vid], known.get("title", ""), known.get("channel", ""), known.get("duration_s"))))
           for vid, known in videos.items() if vid in fresh]
    out += [(r["youtube_id"], differing(r, _renamed(r, fresh)))
            for concept in concepts for r in concept.get("resources", []) if r.get("type") == "video" and r.get("youtube_id") in fresh]
    return out


def rewrite_version(file: dict, fresh: Mapping[str, VideoMeta], gone: Collection[str]) -> dict | None:
    out = copy.deepcopy(file)
    _rewrite_file(out.get("videos", {}), out.get("roadmap", {}).get("concepts", []), fresh, gone)
    return None if out == file else out


def rewrite_core(stored: dict, fresh: Mapping[str, VideoMeta], gone: Collection[str]) -> dict | None:
    out = copy.deepcopy(stored)
    core = out.get("core", {})
    _rewrite_file(core.get("videos", {}), core.get("concepts", []), fresh, gone)
    return None if out == stored else out


def rewrite_ratings(counts: dict, gone: Collection[str]) -> dict | None:
    out = copy.deepcopy(counts)
    for key, value in out.items():
        if key.startswith("rating_module:") and isinstance(value, dict):
            for vid in [v for v in value.get("videos", {}) if v in gone]:
                del value["videos"][vid]
    return None if out == counts else out
