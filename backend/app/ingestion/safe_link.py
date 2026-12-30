"""Ingestion helpers for safe link."""
import asyncio
import ipaddress
import socket
import ssl
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin

import httpx

from app.algorithms.curated_check import LinkResult, openable
from app.ingestion.link_check import HEADERS

Resolver = Callable[[str], Awaitable[list[str]]]
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_V6_INTERNET = ipaddress.ip_network("2000::/3")          # Only globally routable IPv6 addresses are allowed.
# Permanent address errors are not retryable.
_FINDINGS = ("not_https", "not_public", "no_site", "bad_certificate", "too_many_redirects", "bad_redirect")
# Refuse special-use network ranges even if Python marks them public.
_NEVER = tuple(ipaddress.ip_network(n) for n in ("192.0.0.0/24", "192.88.99.0/24", "168.63.129.16/32", "3fff::/20"))


async def resolve(host: str) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(entry[4][0] for entry in found))


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour
        if ip in _NAT64:                    # Check the embedded IPv4 address in NAT64.
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            ip = inner
        elif ip not in _V6_INTERNET:
            return False
    return ip.is_global and not ip.is_multicast and not any(ip in net for net in _NEVER)


def _bad_certificate(error: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = error
    while current and id(current) not in seen:
        if isinstance(current, ssl.SSLCertVerificationError):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _allowed(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):
        return False
    return openable(url) and not parsed.userinfo and parsed.port in (None, 443)


async def check_one(url: str, client: httpx.AsyncClient, *, resolver: Resolver = resolve, max_redirects: int = 4,
                    timeout: float = 10.0) -> LinkResult:
    for _ in range(max_redirects + 1):
        if not url.startswith("https://"):
            return LinkResult(error="not_https")
        if not _allowed(url):
            return LinkResult(error="not_public")
        parsed = httpx.URL(url)
        try:
            host = parsed.raw_host.decode("ascii")
            addresses = await asyncio.wait_for(resolver(host), timeout)
        except socket.gaierror:
            return LinkResult(error="no_site")
        except (OSError, TimeoutError, UnicodeError):
            return LinkResult(error="timeout")
        if not addresses:
            return LinkResult(error="no_site")
        if not all(is_public(a) for a in addresses):
            return LinkResult(error="not_public")
        address = sorted(addresses, key=lambda a: ":" in a)[0]                 # Try IPv4 first for servers without IPv6.
        try:
            async with client.stream("GET", parsed.copy_with(host=address), headers={**HEADERS, "Host": host},
                                     extensions={"sni_hostname": host}, timeout=timeout, follow_redirects=False) as response:
                status, location = response.status_code, response.headers.get("location")
        except httpx.TimeoutException:
            return LinkResult(error="timeout")
        except (httpx.InvalidURL, UnicodeError):     # Reject unsupported redirect schemes.
            return LinkResult(error="bad_redirect")
        except httpx.HTTPError as exc:
            return LinkResult(error="bad_certificate" if _bad_certificate(exc) else type(exc).__name__)
        if status in (301, 302, 303, 307, 308) and location:
            try:
                url = urljoin(url, location)
            except ValueError:
                return LinkResult(error="not_public")
            continue
        return LinkResult(status=status, final_url=url)
    return LinkResult(error="too_many_redirects")


def new_client(**more) -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False, limits=httpx.Limits(max_keepalive_connections=0), **more)


async def check_all(urls: list[str], *, max_redirects: int, timeout: float, total: float, at_once: int = 6,
                    client: httpx.AsyncClient | None = None, resolver: Resolver = resolve) -> dict[str, LinkResult]:
    gate = asyncio.Semaphore(at_once)
    results: dict[str, LinkResult] = {url: LinkResult(error="timeout") for url in urls}
    own = client is None
    client = client or new_client()

    async def one(url: str) -> None:
        async with gate:
            results[url] = await check_one(url, client, resolver=resolver, max_redirects=max_redirects, timeout=timeout)

    async def twice() -> None:
        await asyncio.gather(*(one(u) for u in results))
        slow = [u for u, r in results.items() if r.status is None and r.error not in _FINDINGS]
        await asyncio.gather(*(one(u) for u in slow))

    try:
        await asyncio.wait_for(twice(), total)
    except TimeoutError:
        pass
    finally:
        if own:
            await client.aclose()
    return results
