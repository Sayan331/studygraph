"""
auth.py - checks a Supabase login token (a JWT) and says who the user is.

Why this file exists:
- Sign-in is done by Supabase (GitHub or email magic link). The browser then sends `Authorization: Bearer <token>` to OUR API, and this file decides
  whether the token is real. It checks the signature against the project's PUBLIC keys (JWKS), so the backend needs no shared secret at all.
- Everything that could be forged is checked: only the algorithms we expect (never `none`, never HS256: that blocks the attack of signing a token
  with the public key used as a "secret"), the expiry, the issuer (our project), the audience `authenticated`, a UUID `sub`, role `authenticated`
  (the project's public anon key is also a JWT: it has role `anon` and must not count), and not an anonymous user.
- Keys are fetched with httpx (async, so the server never freezes) and cached for 10 minutes. A token naming an unknown key id may trigger ONE refetch
  per minute (so key rotation works, but a stranger cannot make us hammer Supabase). If Supabase's key endpoint is down: 503 (our problem), never 401
  (which would sign everybody out); if we already hold keys we keep using them.
- Tokens, keys and claims are never logged. Error texts are generic on purpose ("Invalid or expired login.").
"""
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import httpx
import jwt
from jwt import PyJWK

log = logging.getLogger("studygraph.auth")

ALLOWED_ALGORITHMS = ("ES256", "RS256")     # the project signs with ES256; RS256 stays allowed in case the project rotates to an RSA key
AUDIENCE = "authenticated"
INVALID = "Invalid or expired login. Please sign in again."


class AuthError(Exception):
    """Raised for any login problem; carries the HTTP status (401 bad/missing login, 503 we cannot check logins right now) and a safe message."""

    def __init__(self, status_code: int = 401, detail: str = INVALID) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class AuthUser:
    id: str                     # the user's UUID (Supabase auth.users.id), as text
    email: str | None = None
    email_verified: bool = False   # True only when the login provider says the email was verified (GitHub's primary email, or a clicked magic link)
    dev: bool = False              # True only for the local dev bypass (never produced from a token)


def parse_bearer(header: str | None) -> str | None:
    """None if there is no Authorization header; the token for `Bearer <token>`; AuthError(401) for anything else (a half-sent login is never 'anonymous')."""
    if header is None:
        return None
    parts = header.split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise AuthError(401, "Malformed Authorization header. Expected: Bearer <token>.")
    return parts[1]


Fetch = Callable[[], Awaitable[dict]]


class JwksCache:
    """The project's public signing keys, cached. `fetch` and `clock` are parameters so tests need no network and no waiting."""

    def __init__(self, url: str = "", fetch: Fetch | None = None, ttl: float = 600.0, min_refetch: float = 60.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._url, self._ttl, self._min_refetch, self._clock = url, ttl, min_refetch, clock
        self._fetch = fetch or self._http_fetch
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at: float | None = None

    async def _http_fetch(self) -> dict:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(self._url)
            response.raise_for_status()
            return response.json()

    async def _refresh(self) -> None:
        try:
            document = await self._fetch()
            keys = {k["kid"]: PyJWK.from_dict(k) for k in document.get("keys", []) if "kid" in k}
        except Exception:                                               # noqa: BLE001 - any failure here means "cannot reach the keys"
            log.warning("could not fetch the login signing keys (JWKS)")
            self._fetched_at = self._clock() if self._keys else None   # with old keys in hand, wait a minute before trying again
            if not self._keys:
                raise AuthError(503, "Sign-in is temporarily unavailable. Please try again in a moment.") from None
            return
        self._keys, self._fetched_at = keys, self._clock()

    async def key_for(self, kid: str) -> PyJWK:
        now = self._clock()
        if self._fetched_at is None or now - self._fetched_at > self._ttl:
            await self._refresh()
        if kid not in self._keys and self._fetched_at is not None and self._clock() - self._fetched_at >= self._min_refetch:
            await self._refresh()                                       # a rotated key: look again, but at most once a minute
        key = self._keys.get(kid)
        if key is None:
            raise AuthError(401)
        return key


async def verify_token(token: str, *, keys: JwksCache, issuer: str, audience: str = AUDIENCE) -> AuthUser:
    """The user behind a login token, or AuthError."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise AuthError(401) from None
    alg, kid = header.get("alg"), header.get("kid")
    if alg not in ALLOWED_ALGORITHMS or not isinstance(kid, str) or not kid:
        raise AuthError(401)                                            # decided on the header alone: no key lookup, no network
    key = await keys.key_for(kid)
    try:
        claims = jwt.decode(token, key.key, algorithms=[alg], audience=audience, issuer=issuer, leeway=10,
                            options={"require": ["exp", "sub", "aud", "iss"]})
    except jwt.PyJWTError:
        raise AuthError(401) from None
    if claims.get("role") != "authenticated" or claims.get("is_anonymous") is True:
        raise AuthError(401)
    try:
        user_id = str(UUID(str(claims["sub"])))
    except ValueError:
        raise AuthError(401) from None
    email = claims.get("email")
    meta = claims.get("user_metadata")
    # Supabase copies the provider's facts into the token's `user_metadata`; only a real boolean True counts ("true" the string, 1, or a missing key do not).
    verified = (isinstance(meta, dict) and meta.get("email_verified") is True) or claims.get("email_verified") is True
    return AuthUser(id=user_id, email=email if isinstance(email, str) else None, email_verified=verified)


@lru_cache
def default_keys() -> JwksCache:
    """The one cache the running server uses, pointed at this project's JWKS."""
    from app.settings import get_settings
    return JwksCache(url=f"{get_settings().supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json")


def expected_issuer() -> str:
    from app.settings import get_settings
    return f"{get_settings().supabase_url.rstrip('/')}/auth/v1"
