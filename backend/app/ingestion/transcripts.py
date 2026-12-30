"""Fetch timed transcripts from Supadata."""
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
    """A transcript could not be fetched."""


class NoTranscript(TranscriptError):
    """No transcript is available."""


class ProviderBusy(TranscriptError):
    """The provider rate-limited the request."""


class ProviderFailed(TranscriptError):
    """The provider failed to return a transcript."""


class TranscriptProvider(Protocol):
    async def fetch(self, youtube_id: str) -> list[TranscriptSegment]: ...


def segments_from_content(content: list[dict]) -> list[TranscriptSegment]:
    """Convert Supadata segments to seconds."""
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
        self.fetch_log: list[dict] = []
        self.last_meta: dict = {}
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
            self.fetch_log.pop()
            raise
        except (ProviderFailed, ProviderBusy):
            entry["outcome"] = "failed"
            raise
        finally:
            if self.fetch_log and self.fetch_log[-1] is entry:
                entry["seconds"] = round(self._clock() - started, 1)
                log.info("supadata fetch %s: %s path, %d polls, %.1fs, %s", youtube_id, entry["path"], entry["polls"], entry["seconds"], entry["outcome"])

    async def _fetch(self, youtube_id: str, entry: dict) -> list[TranscriptSegment]:
        await self._ledger.spend("supadata_credits", 1)
        try:
            response = await self._send(BASE, {"url": f"https://www.youtube.com/watch?v={youtube_id}",
                                               "lang": "en", "mode": "native"})
        except ProviderFailed:
            await self._ledger.refund("supadata_credits", 1)
            raise
        status = response.status_code
        if status == 200:
            return self._parse(response)
        if status == 202:
            entry["path"] = "async"
            return await self._poll(response, entry)
        if status == 206:
            raise NoTranscript(f"Video {youtube_id} has no captions.")
        if status == 429:
            await self._ledger.refund("supadata_credits", 1)
            raise ProviderBusy("Supadata rate limit reached; try again later.")
        if status >= 500:
            await self._ledger.refund("supadata_credits", 1)
            raise ProviderFailed(f"Supadata answered HTTP {status} (not charged).")
        raise ProviderFailed(f"Supadata answered HTTP {status}.")      # 4xx responses keep the reserved credit.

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
    """Provides saved transcripts for tests."""

    def __init__(self, transcripts: dict[str, list[TranscriptSegment]]) -> None:
        self.transcripts = transcripts
        self.calls: list[str] = []

    async def fetch(self, youtube_id: str) -> list[TranscriptSegment]:
        self.calls.append(youtube_id)
        if youtube_id not in self.transcripts:
            raise NoTranscript(f"No fixture for {youtube_id}.")
        return self.transcripts[youtube_id]
