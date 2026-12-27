"""
link_check.py - opens each web address once and reports how the site answered (the page itself is not read).

Why this file exists: a curated roadmap must not send learners to pages that do not exist. A few links at a time, one request each, with a
User-Agent that says honestly which app is asking and where to read about it (never a browser's name, never a person's email). Some sites,
Wikipedia among them, refuse a checker that does not say who it is. A link that gave no answer at all (a timeout, a dropped connection, a name that did not
resolve) is asked once more, alone and with more time: with hundreds of links one of them often fails for a moment. A link that answered, even
with an error status, is not asked again. Judging the answers is done in app/algorithms/curated_check.py.
"""
import asyncio
import socket

import httpx

from app.algorithms.curated_check import LinkResult, openable

USER_AGENT = "StudyGraph-link-check/1.0 (+https://studygraph.sayansadhukhan.dev)"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,*/*"}
RETRY_PAUSE_S = 3.0             # before the second try of a link that did not answer
RETRY_TIMEOUT_S = 45.0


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
    for url in [u for u, r in results.items() if r.status is None]:          # one at a time: nothing else competes for the connection
        await asyncio.sleep(pause_s)
        results[url] = await _open(client, url, timeout=RETRY_TIMEOUT_S)
    return results
