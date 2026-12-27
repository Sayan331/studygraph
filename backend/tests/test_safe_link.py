"""
test_safe_link.py - opening a stranger's link never reaches a private address: directly, through a name, or through a redirect.

Why this file exists: no network is used. A made-up name server says where a name points and a made-up web server answers, so every trick can be
played and what was really requested can be looked at.
"""
import asyncio
import socket
import ssl

import httpx
import pytest

from app.ingestion import safe_link

PUBLIC = "93.184.216.34"


class Web:
    """Names and their addresses, and what each URL (by name) answers. Records what was asked of which address."""

    def __init__(self, names: dict[str, list[str]] | None = None, pages: dict[str, tuple[int, str]] | None = None) -> None:
        self.names = names or {}
        self.pages = pages or {}
        self.asked: list[tuple[str, str, str]] = []          # (address connected to, Host header, name the certificate is checked for)

    async def resolve(self, host: str) -> list[str]:
        if host not in self.names:
            raise socket.gaierror("no such host")
        return self.names[host]

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        self.asked.append((request.url.host, host, request.extensions.get("sni_hostname")))
        status, location = self.pages.get(f"https://{host}{request.url.raw_path.decode()}", (200, ""))
        return httpx.Response(status, headers={"location": location} if location else {})

    def check(self, *urls: str, **more) -> dict:
        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(self.handle)) as client:
                return await safe_link.check_all(list(urls), client=client, resolver=self.resolve,
                                                 **({"max_redirects": 4, "timeout": 5, "total": 20} | more))
        return asyncio.run(run())


@pytest.mark.parametrize("address", [
    "127.0.0.1", "0.0.0.0", "10.1.2.3", "172.16.0.9", "192.168.1.1", "169.254.169.254", "100.64.0.1", "224.0.0.1", "255.255.255.255",
    "::1", "::", "fe80::1", "fc00::1", "fd00:ec2::254", "::ffff:127.0.0.1", "::ffff:169.254.169.254", "2002:7f00:1::", "64:ff9b::7f00:1",
    "ff02::1", "not an address"])
def test_private_addresses(address):
    assert safe_link.is_public(address) is False


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "2606:2800:220:1:248:1893:25c8:1946", "64:ff9b::689a:5969"])
def test_public_addresses(address):
    assert safe_link.is_public(address) is True


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"])
def test_a_name_that_points_inside_is_never_connected_to(address):
    web = Web({"sneaky.example.com": [address]})
    assert web.check("https://sneaky.example.com/a")["https://sneaky.example.com/a"].error == "not_public" and web.asked == []


def test_one_private_address_among_public_ones_is_enough_to_refuse():
    web = Web({"mixed.example.com": [PUBLIC, "192.168.0.1"]})
    assert web.check("https://mixed.example.com/")["https://mixed.example.com/"].error == "not_public" and web.asked == []


def test_the_connection_goes_to_the_address_that_was_checked():
    web = Web({"docs.example.com": ["2606:2800:220:1:248:1893:25c8:1946", PUBLIC]})
    got = web.check("https://docs.example.com/guide?x=1")["https://docs.example.com/guide?x=1"]
    assert got.status == 200 and web.asked == [(PUBLIC, "docs.example.com", "docs.example.com")]


@pytest.mark.parametrize("target,error", [
    ("https://inside.example.com/", "not_public"), ("https://127.0.0.1/admin", "not_public"), ("https://localhost/", "not_public"),
    ("http://docs.example.com/plain", "not_https"), ("https://docs.example.com:22/", "not_public"),
    ("https://user:secret@docs.example.com/", "not_public"), ("file:///etc/passwd", "not_https")])
def test_a_redirect_is_checked_like_the_first_address(target, error):
    web = Web({"docs.example.com": [PUBLIC], "inside.example.com": ["10.0.0.1"]}, {"https://docs.example.com/a": (302, target)})
    assert web.check("https://docs.example.com/a")["https://docs.example.com/a"].error == error
    assert [a for a, _, _ in web.asked] == [PUBLIC]                       # only the first page was asked


def test_a_public_redirect_is_followed_and_a_circle_is_given_up():
    web = Web({"a.example.com": [PUBLIC], "b.example.com": [PUBLIC]},
              {"https://a.example.com/old": (301, "/new"), "https://a.example.com/new": (302, "https://b.example.com/x"),
               "https://a.example.com/loop": (302, "/loop")})
    got = web.check("https://a.example.com/old", "https://a.example.com/loop")
    assert got["https://a.example.com/old"].status == 200 and got["https://a.example.com/old"].final_url == "https://b.example.com/x"
    assert got["https://a.example.com/loop"].error == "too_many_redirects"


def test_an_untrusted_certificate_is_named():
    web = Web({"a.example.com": [PUBLIC]})

    def untrusted(request):
        raise httpx.ConnectError("x", request=request) from ssl.SSLCertVerificationError("self-signed")

    web.handle = untrusted
    assert web.check("https://a.example.com/")["https://a.example.com/"].error == "bad_certificate"


def test_an_unknown_name_a_missing_page_and_a_slow_one():
    web = Web({"a.example.com": [PUBLIC]}, {"https://a.example.com/gone": (404, "")})
    got = web.check("https://a.example.com/gone", "https://nowhere.example.com/")
    assert got["https://a.example.com/gone"].status == 404 and got["https://nowhere.example.com/"].error == "no_site"

    async def never(_host):
        await asyncio.sleep(30)

    web.resolve = never
    assert web.check("https://a.example.com/", total=0.2)["https://a.example.com/"].error == "timeout"
