"""
transcripts.py - gets the timed transcript of one YouTube video from a provider (Supadata), safely.

Why this file exists:
- A transcript costs a scarce, shared Supadata credit. Everything here is built to never waste
  or overspend one:
  * `mode=native` ONLY: we use existing captions (1 credit). AI-generated transcripts cost 2 credits per
    minute and are never requested.
  * A credit is reserved in the ledger BEFORE the request. If the cap is reached `BudgetExceeded` is raised
    and nothing is sent. If Supadata answers with a server error (5xx), a rate limit (429) or the network
    fails, it says it did not charge, so the credit is refunded.
  * No retry loops: one request per video. A failure is reported to the caller, who decides.
- `TranscriptProvider` is the interface; `SupadataProvider` is the real one and `FixtureProvider` serves saved
  transcripts in tests and offline development.
- Transcript text stays on the server.

Supadata behaviour (from its documentation, read 19 Dec 2026):
- 200: `content` is a list of {text, offset (ms), duration (ms), lang}. We convert to seconds.
- 202: the documentation says this is for long videos (> 20 min), BUT measured 20 Dec 2026: in `mode=native` Supadata answered a 100-minute
  and a 49-minute video with 200 (sync, 4-6 s), so the 202 branch is handled and tested but has never been seen live. `fetch_log` records
  which branch each fetch took. If it comes: the body holds a `jobId` and we poll `GET /v1/transcript/{jobId}` (polling
  is free) until `completed` or `failed`, within `poll_timeout_seconds`.
- 206: the video has no captions -> `NoTranscript` (credit kept: the docs are unclear whether it is charged,
  and we assume the stricter case).
- Requests are spaced at least 1 second apart (free plan: 1 request per second).
The API key goes in a header and is never part of any error message.
"""
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

import httpx

from app.ingestion.ledger import BudgetExceeded, Ledger
from app.limits import SupadataLimits, get_limits
from app.schemas.resources import TranscriptSegment

log = logging.getLogger("studygraph.supadata")

BASE = "https://api.supadata.ai/v1/transcript"


class TranscriptError(Exception):
    """Base class: the transcript could not be fetched. Messages never contain the API key."""


class NoTranscript(TranscriptError):
    """The video has no captions (or the provider has none for it). Worth remembering: asking again is wasted."""


class ProviderBusy(TranscriptError):
    """Rate limited (429). Not charged; try again later."""


class ProviderFailed(TranscriptError):
    """Server error, network error, bad response or a timed-out job."""


class TranscriptProvider(Protocol):
    async def fetch(self, youtube_id: str) -> list[TranscriptSegment]: ...


def segments_from_content(content: list[dict]) -> list[TranscriptSegment]:
    """Supadata's {text, offset, duration} in milliseconds -> TranscriptSegment in seconds."""
    out = []
    for item in content:
        start = float(item["offset"]) / 1000
        out.append(TranscriptSegment(text=str(item["text"]), start_s=start, end_s=start + float(item.get("duration", 0)) / 1000))
    return out


class SupadataProvider:
    def __init__(
        self, api_key: str, ledger: Ledger, http: httpx.AsyncClient | None = None, limits: SupadataLimits | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._key = api_key
        self._ledger = ledger
        self._http = http or httpx.AsyncClient(timeout=60)
        self._limits = limits or get_limits().supadata
        self._sleep, self._clock = sleep, clock
        self._last_request = -1e9
        self.fetch_log: list[dict] = []   # one entry per fetch: video, path (sync | async), polls, seconds, outcome (proves which branch ran)
        self.last_meta: dict = {}          # `source`, `lang`, `availableLangs` of the latest transcript response (for diagnostics)
        self._pace = asyncio.Lock()

    async def _send(self, url: str, params: dict | None = None) -> httpx.Response:
        async with self._pace:                                         # keep requests >= 1 s apart
            wait = 1.0 - (self._clock() - self._last_request)
            if wait > 0:
                await self._sleep(wait)
            self._last_request = self._clock()
        try:
            return await self._http.get(url, params=params, headers={"x-api-key": self._key})
        except httpx.HTTPError as exc:
            raise ProviderFailed(f"Supadata request failed: {type(exc).__name__}") from None

    async def fetch(self, youtube_id: str) -> list[TranscriptSegment]:
        started = self._clock()
        entry = {"video": youtube_id, "path": "sync", "polls": 0, "seconds": 0.0, "outcome": "ok"}
        self.fetch_log.append(entry)
        try:
            return await self._fetch(youtube_id, entry)
        except NoTranscript:
            entry["outcome"] = "no_transcript"
            raise
        except BudgetExceeded:
            self.fetch_log.pop()                                       # refused before any request: not a fetch
            raise
        except (ProviderFailed, ProviderBusy):
            entry["outcome"] = "failed"
            raise
        finally:
            if self.fetch_log and self.fetch_log[-1] is entry:
                entry["seconds"] = round(self._clock() - started, 1)
                log.info("supadata fetch %s: %s path, %d polls, %.1fs, %s", youtube_id, entry["path"], entry["polls"], entry["seconds"], entry["outcome"])

    async def _fetch(self, youtube_id: str, entry: dict) -> list[TranscriptSegment]:
        await self._ledger.spend("supadata_credits", 1)               # reserve; raises BudgetExceeded at the cap
        try:
            response = await self._send(BASE, {"url": f"https://www.youtube.com/watch?v={youtube_id}",
                                               "lang": "en", "mode": "native"})
        except ProviderFailed:
            await self._ledger.refund("supadata_credits", 1)           # the request never completed
            raise
        status = response.status_code
        if status == 200:
            return self._parse(response)
        if status == 202:
            entry["path"] = "async"                                     # a long video: Supadata answered "accepted" and we poll for it
            return await self._poll(response, entry)
        if status == 206:
            raise NoTranscript(f"Video {youtube_id} has no captions.")
        if status == 429:
            await self._ledger.refund("supadata_credits", 1)
            raise ProviderBusy("Supadata rate limit reached; try again later.")
        if status >= 500:
            await self._ledger.refund("supadata_credits", 1)
            raise ProviderFailed(f"Supadata answered HTTP {status} (not charged).")
        raise ProviderFailed(f"Supadata answered HTTP {status}.")      # 4xx: bad key, bad request; credit stays reserved

    def _parse(self, response: httpx.Response) -> list[TranscriptSegment]:
        try:
            body = response.json()
            self.last_meta = {k: body.get(k) for k in ("source", "lang", "availableLangs")}
            content = body["content"]
            if not isinstance(content, list):
                raise TypeError("content is not a list")
            segments = segments_from_content(content)
        except (KeyError, TypeError, ValueError):
            raise ProviderFailed("Supadata sent a transcript in an unexpected format.") from None
        if not segments:
            raise NoTranscript("Supadata returned an empty transcript.")
        return segments

    async def _poll(self, first: httpx.Response, entry: dict | None = None) -> list[TranscriptSegment]:
        try:
            job_id = first.json()["jobId"]
        except (KeyError, ValueError):
            raise ProviderFailed("Supadata accepted a long video but sent no job id.") from None
        deadline = self._clock() + self._limits.poll_timeout_seconds
        while True:
            await self._sleep(self._limits.poll_interval_seconds)
            if entry is not None:
                entry["polls"] += 1
            response = await self._send(f"{BASE}/{job_id}")
            if response.status_code >= 500:
                raise ProviderFailed(f"Supadata answered HTTP {response.status_code} while polling.")
            if response.status_code == 200:
                body = response.json()
                status = body.get("status")
                if status == "completed" or ("content" in body and status is None):
                    return self._parse(response)
                if status == "failed":
                    raise ProviderFailed("Supadata could not produce the transcript (job failed).")
            if self._clock() >= deadline:
                raise ProviderFailed("Supadata did not finish the long video in time.")


class FixtureProvider:
    """Serves saved transcripts (offline development and tests). Counts calls so tests can prove caching."""

    def __init__(self, transcripts: dict[str, list[TranscriptSegment]]) -> None:
        self.transcripts = transcripts
        self.calls: list[str] = []

    async def fetch(self, youtube_id: str) -> list[TranscriptSegment]:
        self.calls.append(youtube_id)
        if youtube_id not in self.transcripts:
            raise NoTranscript(f"No fixture for {youtube_id}.")
        return self.transcripts[youtube_id]
