"""
link_check.py - opens each web address once and reports how the site answered (the page itself is not read).

Why this file exists: a curated roadmap must not send learners to pages that do not exist. A few links at a time, one request each, with a plain
User-Agent that says nothing about who is running it. Judging the answers is done in app/algorithms/curated_check.py.
"""
import asyncio
import socket

import httpx

from app.algorithms.curated_check import LinkResult, openable

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; link-check/1.0)", "Accept": "text/html,*/*"}


def _no_such_host(error: BaseException) -> bool:
    """True if the connection failed because the name does not exist (a DNS failure), somewhere in the chain of causes."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current and id(current) not in seen:
        if isinstance(current, socket.gaierror):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


async def _open(client: httpx.AsyncClient, url: str) -> LinkResult:
    try:
        async with client.stream("GET", url, headers=HEADERS) as response:
            final = str(response.url)
            return LinkResult(status=response.status_code, final_url=final if openable(final) else None)
    except httpx.TimeoutException:
        return LinkResult(error="timeout")
    except httpx.ConnectError as exc:
        return LinkResult(error="no_site" if _no_such_host(exc) else "connection failed")
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        return LinkResult(error=type(exc).__name__)


async def open_links(urls: list[str], client: httpx.AsyncClient, at_once: int = 6) -> dict[str, LinkResult]:
    gate = asyncio.Semaphore(at_once)

    async def one(url: str) -> LinkResult:
        async with gate:
            return await _open(client, url)

    return dict(zip(urls, await asyncio.gather(*(one(u) for u in urls))))
