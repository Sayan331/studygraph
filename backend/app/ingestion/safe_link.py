"""
safe_link.py - opens a web address that a stranger wrote, without ever reaching a private address.

Why this file exists:
- The page links of a pasted answer are untrusted. A link could point at this server itself or at the network around it (a cloud machine answers
  private questions on such addresses), directly, through a name that resolves there, or through a redirect from a public page.
- So every step is checked: https only, a named host, every address the name resolves to must be public, and the connection goes to the very
  address that was checked (a name cannot answer differently a moment later). Redirects are followed one at a time, each checked the same way.
  The page itself is never read.
- A page that gave no answer (too slow, a dropped connection) is asked once more, after all the others, within the same total time.

Things a beginner may find surprising:
- Python's own "is this address public?" is not trusted alone: 3.12.1 says yes to some internal ones (`fec0::1`, `::127.0.0.1`, `192.0.0.192`), and
  the answer differs between patch versions. The ranges are written out here.
- The request is sent to the IP number, with the name in the `Host` header and in `sni_hostname`, so the certificate is still checked for the name.
- `trust_env=False`: a proxy set on the machine would resolve the name itself and undo the check.
"""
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
_V6_INTERNET = ipaddress.ip_network("2000::/3")          # the only IPv6 space given out for the public internet
# These `error` words are a finding about the address, not a slow answer: asking again would change nothing.
_FINDINGS = ("not_https", "not_public", "no_site", "bad_certificate", "too_many_redirects", "bad_redirect")
# Refused whatever Python says: protocol assignments (one cloud answers private questions at 192.0.0.192), an old relay range, another cloud's
# platform address, and an IPv6 range kept for examples.
_NEVER = tuple(ipaddress.ip_network(n) for n in ("192.0.0.0/24", "192.88.99.0/24", "168.63.129.16/32", "3fff::/20"))


async def resolve(host: str) -> list[str]:
    """Every address of a name."""
    found = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(entry[4][0] for entry in found))


def is_public(address: str) -> bool:
    """A normal internet address: not this computer, not a private network, not a link-local or reserved range."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour
        if ip in _NAT64:                    # how an IPv6-only network writes an IPv4 address: judge the address inside it
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            ip = inner
        elif ip not in _V6_INTERNET:
            return False
    return ip.is_global and not ip.is_multicast and not any(ip in net for net in _NEVER)


def _bad_certificate(error: BaseException) -> bool:
    """True if the connection failed because the site's certificate could not be trusted, somewhere in the chain of causes."""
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
    """How the address answered. `error`: "not_https", "not_public", "no_site", "bad_certificate", "too_many_redirects", "bad_redirect",
    "timeout" or another short word. Only the status line and headers are received: the page is never downloaded."""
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
        address = sorted(addresses, key=lambda a: ":" in a)[0]                 # IPv4 first: not every server has IPv6
        try:
            async with client.stream("GET", parsed.copy_with(host=address), headers={**HEADERS, "Host": host},
                                     extensions={"sni_hostname": host}, timeout=timeout, follow_redirects=False) as response:
                status, location = response.status_code, response.headers.get("location")
        except httpx.TimeoutException:
            return LinkResult(error="timeout")
        except (httpx.InvalidURL, UnicodeError):     # the first address was checked already: this is a redirect to javascript:, data: or nonsense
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
    """`trust_env=False`: see above. No connection is kept for a second request: connections are filed under the IP number, so a kept one, its
    certificate checked for one name, could be used for another name at the same address. An unread page closes the connection anyway; this makes
    that a rule instead of a side effect."""
    return httpx.AsyncClient(trust_env=False, limits=httpx.Limits(max_keepalive_connections=0), **more)


async def check_all(urls: list[str], *, max_redirects: int, timeout: float, total: float, at_once: int = 6,
                    client: httpx.AsyncClient | None = None, resolver: Resolver = resolve) -> dict[str, LinkResult]:
    """Every address, a few at a time, within `total` seconds together; one not reached in time counts as "timeout". Those that gave no answer are
    asked a second time, inside the same `total`."""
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
