import re
from collections.abc import Iterable

import httpx

from app.algorithms.curated_check import VideoFacts
from app.ingestion.ledger import Ledger
from app.schemas.resources import Chapter, ChannelInfo, VideoMeta

BASE = "https://www.googleapis.com/youtube/v3"
_DURATION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")
_CHAPTER_LINE = re.compile(r"^[^\w()\[\]]*\(?((?:\d{1,2}:)?\d{1,2}:\d{2})\)?\s*[-–—:|]?\s*(.+?)\s*$")


_END_TIME = re.compile(r"(?<![^\s(\[\-–—:|])((?:\d{1,2}:)?\d{1,2}:\d{2})[)\]]?$")
MAX_END_TITLE = 100


class YouTubeError(Exception):
    """A YouTube request failed. The message never contains the key or the URL."""


def parse_duration(value: str) -> int:
    match = _DURATION.match(value or "")
    if not match:
        raise ValueError(f"not an ISO-8601 duration: {value!r}")
    days, hours, minutes, seconds = (int(x or 0) for x in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def _to_seconds(stamp: str) -> int:
    parts = [int(p) for p in stamp.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts
    return h * 3600 + m * 60 + s


def _in_order(found: list[Chapter]) -> list[Chapter]:
    first = next((i for i, c in enumerate(found) if c.start_s == 0), None)
    if first is None:
        return []
    chains = [[found[first]]]
    for chapter in found[first + 1:]:
        before = [chain for chain in chains if chain[-1].start_s < chapter.start_s]
        if before:
            chains.append(max(before, key=len) + [chapter])
    return max(chains, key=len)


def _end_chapter(line: str) -> Chapter | None:
    m = _END_TIME.search(line)
    if not m:
        return None
    title = line[:m.start()].lstrip(" \t-–—•*►|").rstrip(" \t-–—:|([•·.…")
    if len(title) > MAX_END_TITLE or "://" in title or not any(c.isalpha() for c in title):
        return None
    return Chapter(title=title, start_s=_to_seconds(m.group(1)))


def _end_chapters(lines: list[str]) -> list[Chapter]:
    blocks: list[list[Chapter]] = [[]]
    for line in lines:
        line = line.strip()
        if not line:
            continue
        chapter = None if _CHAPTER_LINE.match(line) else _end_chapter(line)
        if chapter:
            blocks[-1].append(chapter)
        elif blocks[-1]:
            blocks.append([])
    return max((_in_order(block) for block in blocks), key=len)


def parse_chapters(description: str, duration_s: int | None = None) -> list[Chapter]:
    lines = (description or "").splitlines()
    found: list[Chapter] = []
    for line in lines:
        m = _CHAPTER_LINE.match(line)
        if m:
            found.append(Chapter(title=m.group(2), start_s=_to_seconds(m.group(1))))
    found = _in_order(found)
    if len(found) < 3:
        found = _end_chapters(lines)
    if len(found) < 3:
        return []
    if duration_s and found[-1].start_s >= duration_s:
        return []
    return found


def parse_video(item: dict) -> VideoMeta:
    snippet, details = item.get("snippet", {}), item.get("contentDetails", {})
    duration = parse_duration(details.get("duration", "PT0S"))
    description = snippet.get("description", "")
    return VideoMeta(
        youtube_id=item["id"], title=snippet.get("title", ""), description=description,
        channel_id=snippet.get("channelId", ""), channel_title=snippet.get("channelTitle", ""),
        duration_s=duration, published_at=snippet.get("publishedAt"),
        has_captions=str(details.get("caption", "false")).lower() == "true",
        chapters=parse_chapters(description, duration))


def facts_from(item: dict) -> VideoFacts:
    video = parse_video(item)
    status, details = item.get("status", {}), item.get("contentDetails", {})
    region = details.get("regionRestriction", {})
    return VideoFacts(
        title=video.title, channel=video.channel_title, duration_s=video.duration_s,
        chapters=tuple((int(c.start_s), c.title) for c in video.chapters),
        privacy=status.get("privacyStatus", "public"), upload_status=status.get("uploadStatus", "processed"),
        live=item.get("snippet", {}).get("liveBroadcastContent", "none"),
        blocked_in_india="IN" in region.get("blocked", []) or ("allowed" in region and "IN" not in region["allowed"]),
        age_restricted=details.get("contentRating", {}).get("ytRating") == "ytAgeRestricted",
        views=int(item["statistics"]["viewCount"]) if "viewCount" in item.get("statistics", {}) else None)


def _batches(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


class YouTubeClient:
    def __init__(self, api_key: str, ledger: Ledger, http: httpx.AsyncClient | None = None) -> None:
        self._key = api_key
        self._ledger = ledger
        self._http = http or httpx.AsyncClient(timeout=20)

    async def _get(self, path: str, units: int, params: dict) -> dict:
        await self._ledger.spend("youtube_units", units)
        try:
            response = await self._http.get(f"{BASE}/{path}", params={**params, "key": self._key})
        except httpx.HTTPError as exc:
            raise YouTubeError(f"YouTube request '{path}' failed: {type(exc).__name__}") from None
        if response.status_code != 200:
            reason = ""
            try:
                reason = response.json()["error"]["errors"][0]["reason"]
            except Exception:
                pass
            raise YouTubeError(f"YouTube request '{path}' answered HTTP {response.status_code} {reason}".strip())
        return response.json()

    async def channel_by_handle(self, handle: str) -> ChannelInfo | None:
        data = await self._get("channels", 1, {"part": "snippet,contentDetails", "forHandle": handle})
        items = data.get("items") or []
        if not items:
            return None
        item = items[0]
        return ChannelInfo(channel_id=item["id"], handle=handle, title=item["snippet"]["title"],
                           uploads_playlist_id=item["contentDetails"]["relatedPlaylists"]["uploads"])

    async def list_upload_ids(self, uploads_playlist_id: str, cap: int) -> list[str]:
        ids: list[str] = []
        token: str | None = None
        while len(ids) < cap:
            params = {"part": "contentDetails", "playlistId": uploads_playlist_id, "maxResults": min(50, cap - len(ids))}
            if token:
                params["pageToken"] = token
            data = await self._get("playlistItems", 1, params)
            ids += [it["contentDetails"]["videoId"] for it in data.get("items", [])]
            token = data.get("nextPageToken")
            if not token:
                break
        return ids[:cap]

    async def video_details(self, video_ids: list[str]) -> list[VideoMeta]:
        return [parse_video(item) for item in await self.video_items(video_ids)]

    async def video_items(self, video_ids: list[str], parts: str = "snippet,contentDetails") -> list[dict]:
        out: list[dict] = []
        for batch in _batches(list(dict.fromkeys(video_ids)), 50):
            data = await self._get("videos", 1, {"part": parts, "id": ",".join(batch), "maxResults": 50})
            out += data.get("items", [])
        return out

    async def lookup(self, resource: str, ids: list[str], parts: str) -> list[dict]:
        try:
            data = await self._get(f"{resource}s", 1, {"part": parts, "id": ",".join(ids), "maxResults": 50})
        except ValueError:
            raise YouTubeError(f"YouTube request '{resource}s' answered with something that is not JSON") from None
        if not isinstance(data, dict) or data.get("kind") != f"youtube#{resource}ListResponse":
            raise YouTubeError(f"YouTube request '{resource}s' answered with an unexpected body")
        items = data.get("items")
        if items is None and data.get("pageInfo", {}).get("totalResults") == 0:
            items = []
        if not isinstance(items, list):
            raise YouTubeError(f"YouTube request '{resource}s' answered without a list of items")
        return items

    async def search_video_ids(self, query: str, max_results: int = 10) -> list[str]:
        data = await self._get("search", 100, {"part": "id", "q": query, "type": "video", "maxResults": max_results,
                                               "videoCaption": "closedCaption"})
        return [it["id"]["videoId"] for it in data.get("items", []) if it.get("id", {}).get("videoId")]

    async def aclose(self) -> None:
        await self._http.aclose()
