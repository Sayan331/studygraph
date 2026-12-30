"""Validate login tokens and identify their users."""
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

ALLOWED_ALGORITHMS = ("ES256", "RS256")     # Allow ES256 and RSA signing keys for rotation.
AUDIENCE = "authenticated"
INVALID = "Invalid or expired login. Please sign in again."


class AuthError(Exception):

    def __init__(self, status_code: int = 401, detail: str = INVALID) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class AuthUser:
    id: str
    email: str | None = None
    email_verified: bool = False
    dev: bool = False


def parse_bearer(header: str | None) -> str | None:
    if header is None:
        return None
    parts = header.split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise AuthError(401, "Malformed Authorization header. Expected: Bearer <token>.")
    return parts[1]


Fetch = Callable[[], Awaitable[dict]]


class JwksCache:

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
            self._fetched_at = self._clock() if self._keys else None   # Reuse cached keys briefly during a provider outage.
            if not self._keys:
                raise AuthError(503, "Sign-in is temporarily unavailable. Please try again in a moment.") from None
            return
        self._keys, self._fetched_at = keys, self._clock()

    async def key_for(self, kid: str) -> PyJWK:
        now = self._clock()
        if self._fetched_at is None or now - self._fetched_at > self._ttl:
            await self._refresh()
        if kid not in self._keys and self._fetched_at is not None and self._clock() - self._fetched_at >= self._min_refetch:
            await self._refresh()                                       # Refresh once when a token uses a new signing key.
        key = self._keys.get(kid)
        if key is None:
            raise AuthError(401)
        return key


async def verify_token(token: str, *, keys: JwksCache, issuer: str, audience: str = AUDIENCE) -> AuthUser:
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise AuthError(401) from None
    alg, kid = header.get("alg"), header.get("kid")
    if alg not in ALLOWED_ALGORITHMS or not isinstance(kid, str) or not kid:
        raise AuthError(401)                                            # Reject malformed headers before key lookup.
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
    # Require an actual boolean true for verified email.
    verified = (isinstance(meta, dict) and meta.get("email_verified") is True) or claims.get("email_verified") is True
    return AuthUser(id=user_id, email=email if isinstance(email, str) else None, email_verified=verified)


@lru_cache
def default_keys() -> JwksCache:
    from app.settings import get_settings
    return JwksCache(url=f"{get_settings().supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json")


def expected_issuer() -> str:
    from app.settings import get_settings
    return f"{get_settings().supabase_url.rstrip('/')}/auth/v1"
