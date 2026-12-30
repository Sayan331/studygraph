"""Ingestion helpers for link check."""
import asyncio
import socket

import httpx

from app.algorithms.curated_check import LinkResult, openable

USER_AGENT = "StudyGraph-link-check/1.0 (+https://studygraph.sayansadhukhan.dev)"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,*/*"}
RETRY_PAUSE_S = 3.0
RETRY_TIMEOUT_S = 45.0


def _no_such_host(error: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = error
    while current and id(current) not in seen:
        if isinstance(current, socket.gaierror):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


async def _open(client: httpx.AsyncClient, url: str, timeout=httpx.USE_CLIENT_DEFAULT) -> LinkResult:
    try:
        async with client.stream("GET", url, headers=HEADERS, timeout=timeout) as response:
            final = str(response.url)
            return LinkResult(status=response.status_code, final_url=final if openable(final) else None)
    except httpx.TimeoutException:
        return LinkResult(error="timeout")
    except httpx.ConnectError as exc:
        return LinkResult(error="no_site" if _no_such_host(exc) else "connection failed")
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        return LinkResult(error=type(exc).__name__)


async def open_links(urls: list[str], client: httpx.AsyncClient, at_once: int = 6, pause_s: float = RETRY_PAUSE_S) -> dict[str, LinkResult]:
    gate = asyncio.Semaphore(at_once)

    async def one(url: str) -> LinkResult:
        async with gate:
            return await _open(client, url)

    results = dict(zip(urls, await asyncio.gather(*(one(u) for u in urls))))
    for url in [u for u, r in results.items() if r.status is None]:          # Check unanswered links sequentially.
        await asyncio.sleep(pause_s)
        results[url] = await _open(client, url, timeout=RETRY_TIMEOUT_S)
    return results
