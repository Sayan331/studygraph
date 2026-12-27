"""
test_safe_link.py - opening a stranger's link never reaches a private address: directly, through a name, or through a redirect.

Why this file exists: no network is used. A made-up name server says where a name points and a made-up web server answers, so every trick can be
played and what was really requested can be looked at. One test uses a real encrypted server on this PC, because only a real connection shows
which address is dialled and which name the certificate is checked for.
"""
import asyncio
import socket
import ssl
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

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
    "ff02::1", "not an address",
    "100.100.100.200",                                     # one cloud's metadata address
    "192.0.0.192", "192.0.0.8", "168.63.129.16", "192.88.99.1", "198.18.0.1", "240.0.0.1",
    "::7f00:1", "::a9fe:a9fe", "::ffff:0:7f00:1", "fec0::1", "64:ff9b:1::7f00:1", "5f00::1", "4000::1", "3fff::1", "100::1", "2001::1",
    "fe80::1%eth0", "64:ff9b::a9fe:a9fe", "2002:a9fe:a9fe::"])
def test_private_addresses(address):
    assert safe_link.is_public(address) is False


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "2606:2800:220:1:248:1893:25c8:1946", "64:ff9b::689a:5969", "2a00:1450:4009::200e",
                                     "2400:cb00::1"])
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
    ("https://user:secret@docs.example.com/", "not_public"), ("file:///etc/passwd", "not_https"), ("javascript:alert(1)", "bad_redirect"),
    ("data:text/html,<b>x</b>", "bad_redirect"), ("https://xn--/", "bad_redirect"), ("https://[::1]/", "not_public"),
    ("https://169.254.169.254/latest/meta-data/", "not_public"), ("https://[fd00:ec2::254]/", "not_public")])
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


def test_a_slow_page_is_asked_once_more():
    web = Web({"slow.example.com": [PUBLIC], "dead.example.com": [PUBLIC], "gone.example.com": [PUBLIC]},
              {"https://gone.example.com/": (404, "")})
    tries: dict[str, int] = {}
    answer = web.handle

    def slow(request):
        host = request.headers["host"]
        tries[host] = tries.get(host, 0) + 1
        if host == "dead.example.com" or (host == "slow.example.com" and tries[host] == 1):
            raise httpx.ReadTimeout("x", request=request)
        return answer(request)

    web.handle = slow
    got = web.check("https://slow.example.com/", "https://dead.example.com/", "https://gone.example.com/", "https://nowhere.example.com/")
    assert got["https://slow.example.com/"].status == 200 and got["https://dead.example.com/"].error == "timeout"
    assert tries == {"slow.example.com": 2, "dead.example.com": 2, "gone.example.com": 1}     # an answer, even 404, is not asked again


def test_the_second_try_stays_inside_the_total_time():
    web = Web({"a.example.com": [PUBLIC]})
    calls = []

    async def resolver(host):
        calls.append(host)
        if len(calls) > 1:
            await asyncio.sleep(30)
        raise TimeoutError

    web.resolve = resolver
    started = datetime.now(timezone.utc)
    assert web.check("https://a.example.com/", total=0.3)["https://a.example.com/"].error == "timeout"
    assert len(calls) == 2 and datetime.now(timezone.utc) - started < timedelta(seconds=5)


def test_only_a_few_redirects_are_followed():
    web = Web({"a.example.com": [PUBLIC]}, {f"https://a.example.com/{n}": (302, f"/{n + 1}") for n in range(20)})
    assert web.check("https://a.example.com/0")["https://a.example.com/0"].error == "too_many_redirects" and len(web.asked) == 5


def test_the_page_is_never_downloaded():
    class Page(httpx.AsyncByteStream):
        closed = 0

        async def __aiter__(self):
            raise AssertionError("the body was read")
            yield b""

        async def aclose(self):
            Page.closed += 1

    web = Web({"a.example.com": [PUBLIC]})
    web.handle = lambda request: httpx.Response(200, headers={"content-length": str(10**12)}, stream=Page())
    assert web.check("https://a.example.com/big")["https://a.example.com/big"].status == 200 and Page.closed == 1


# ---------------------------------------------------------------- a real connection

def certificate(folder, name: str) -> ssl.SSLContext:
    """A server for `name` with a certificate it signed itself; the file `cert.pem` is what a client must trust."""
    key = ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(key, hashes.SHA256()))
    (folder / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                       serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    return server


def test_a_real_connection_goes_to_the_checked_address_and_checks_the_certificate_for_the_name(tmp_path, monkeypatch):
    """The names exist in no name server, so reaching the server at all proves the checked address was dialled. This PC's own address stands for a
    public one here, and another port than 443 is allowed."""
    server_tls = certificate(tmp_path, "made-up.example.com")
    names, requests = [], []
    server_tls.sni_callback = lambda _sock, name, _ctx: names.append(name)
    monkeypatch.setattr(safe_link, "is_public", lambda address: address == "127.0.0.1")
    monkeypatch.setattr(safe_link, "_allowed", lambda url: True)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")                   # a proxy would look the name up itself: it must be ignored

    async def resolver(_host):
        return ["127.0.0.1"]

    async def answer(reader, writer):
        requests.append((await reader.readuntil(b"\r\n\r\n")).decode().lower())
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")        # would be kept open for a next request
        await writer.drain()
        await reader.read()
        writer.close()

    async def run():
        server = await asyncio.start_server(answer, "127.0.0.1", 0, ssl=server_tls)
        port = server.sockets[0].getsockname()[1]
        trust = ssl.create_default_context(cafile=str(tmp_path / "cert.pem"))
        async with safe_link.new_client(verify=trust) as client:
            results = [await safe_link.check_one(f"https://{host}:{port}/page", client, resolver=resolver, timeout=5)
                       for host in ("made-up.example.com", "made-up.example.com", "other.example.com")]
        server.close()
        return port, results

    port, (first, again, other) = asyncio.run(run())
    assert first.status == 200 and again.status == 200
    assert other.error == "bad_certificate"                                    # the same address: still checked, on a new connection
    assert names == ["made-up.example.com", "made-up.example.com", "other.example.com"]
    assert len(requests) == 2 and f"host: made-up.example.com" in requests[0] and "/page http/1.1" in requests[0]
    assert "studygraph-link-check" in requests[0] and "mozilla" not in requests[0]
