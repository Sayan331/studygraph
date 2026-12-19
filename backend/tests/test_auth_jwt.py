"""
test_auth_jwt.py -: verifying Supabase login tokens with the project's public keys (JWKS), no network.

The tests make their own ES256 key pair and serve it as a fake JWKS, then try the tokens a real attacker (or a bug) could produce:
valid, expired, wrong audience, wrong issuer, no signature (`alg: none`), the "sign with the public key as an HS256 secret" confusion attack,
the project's anon key (role anon), an anonymous user, a missing or non-UUID `sub`, a token signed by some other key, an unknown `kid`.
It also pins the caching rules: keys are reused; an unknown `kid` causes at most one refetch a minute; a JWKS outage is a 503, not a 401.
"""
import asyncio
import json
import time
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.auth import AuthError, JwksCache, parse_bearer, verify_token

ISSUER = "https://example.supabase.co/auth/v1"
KID = "key-1"


def make_key(kid: str = KID):
    private = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private.public_key()))
    jwk.update({"kid": kid, "alg": "ES256", "use": "sig"})
    return private, jwk


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Server:
    """A fake JWKS endpoint that counts how often it is asked."""

    def __init__(self, *jwks):
        self.keys = list(jwks)
        self.calls = 0
        self.down = False

    async def __call__(self):
        self.calls += 1
        if self.down:
            raise ConnectionError("down")
        return {"keys": self.keys}


@pytest.fixture
def world():
    private, jwk = make_key()
    server, clock = Server(jwk), Clock()
    cache = JwksCache(fetch=server, clock=clock)
    return type("W", (), {"private": private, "server": server, "clock": clock, "cache": cache})()


def claims(**over):
    base = {"sub": str(uuid4()), "aud": "authenticated", "iss": ISSUER, "role": "authenticated", "email": "a@example.com",
            "exp": int(time.time()) + 3600, "iat": int(time.time())}
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def sign(private, payload, *, kid=KID, alg="ES256"):
    return jwt.encode(payload, private, algorithm=alg, headers={"kid": kid} if kid else {})


def run(coro):
    return asyncio.run(coro)


def verify(w, token):
    return run(verify_token(token, keys=w.cache, issuer=ISSUER))


def rejected(w, token, status=401):
    with pytest.raises(AuthError) as err:
        verify(w, token)
    assert err.value.status_code == status
    return err.value


# ---------------------------------------------------------------- the good token

def test_a_valid_token_gives_the_user(world):
    c = claims()
    user = verify(world, sign(world.private, c))
    assert user.id == c["sub"] and user.email == "a@example.com"


def test_email_is_optional(world):
    assert verify(world, sign(world.private, claims(email=None))).email is None


def test_a_little_clock_drift_is_tolerated(world):
    assert verify(world, sign(world.private, claims(exp=int(time.time()) - 5)))


# ---------------------------------------------------------------- bad tokens

def test_expired_token(world):
    rejected(world, sign(world.private, claims(exp=int(time.time()) - 600)))


def test_wrong_audience_and_issuer(world):
    rejected(world, sign(world.private, claims(aud="some-other-app")))
    rejected(world, sign(world.private, claims(iss="https://evil.example.com/auth/v1")))
    rejected(world, sign(world.private, claims(aud=None)))
    rejected(world, sign(world.private, claims(iss=None)))


def test_missing_exp_is_rejected(world):
    rejected(world, sign(world.private, claims(exp=None)))


def test_unsigned_token_alg_none(world):
    header = {"alg": "none", "typ": "JWT", "kid": KID}
    import base64
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    token = f"{b64(json.dumps(header).encode())}.{b64(json.dumps(claims()).encode())}."
    rejected(world, token)


def test_hs256_signed_with_the_public_key_is_refused(world):
    """The classic confusion attack: take the PUBLIC key (it is public!), use it as an HMAC secret, claim alg HS256."""
    public_pem = world.private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    import hashlib, hmac, base64                     # built by hand: PyJWT itself refuses to HMAC-sign with a PEM public key
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    signing_input = f"{b64(json.dumps({'alg': 'HS256', 'typ': 'JWT', 'kid': KID}).encode())}.{b64(json.dumps(claims()).encode())}"
    signature = b64(hmac.new(public_pem, signing_input.encode(), hashlib.sha256).digest())
    rejected(world, f"{signing_input}.{signature}")
    assert world.server.calls == 0                       # refused on the algorithm alone, before any key was even looked up


def test_token_signed_by_a_different_key(world):
    other, _ = make_key()
    rejected(world, sign(other, claims()))


def test_anon_key_role_is_refused(world):
    """The project's public anon/publishable key is itself a JWT; it must never count as a user."""
    rejected(world, sign(world.private, claims(role="anon")))
    rejected(world, sign(world.private, claims(role=None)))


def test_anonymous_users_are_refused(world):
    rejected(world, sign(world.private, claims(is_anonymous=True)))
    assert verify(world, sign(world.private, claims(is_anonymous=False)))


def test_sub_must_be_a_uuid(world):
    rejected(world, sign(world.private, claims(sub=None)))
    rejected(world, sign(world.private, claims(sub="not-a-uuid")))
    rejected(world, sign(world.private, claims(sub="")))


def test_garbage_and_missing_kid(world):
    rejected(world, "not.a.jwt")
    rejected(world, "")
    rejected(world, sign(world.private, claims(), kid=None))


def test_error_messages_do_not_leak_details(world):
    err = rejected(world, sign(world.private, claims(aud="x")))
    assert "audience" not in err.detail.lower() and err.detail == "Invalid or expired login. Please sign in again."


# ---------------------------------------------------------------- key cache rules

def test_keys_are_fetched_once_and_reused(world):
    for _ in range(5):
        verify(world, sign(world.private, claims()))
    assert world.server.calls == 1


def test_keys_are_refreshed_after_the_ttl(world):
    verify(world, sign(world.private, claims()))
    world.clock.now += 601
    verify(world, sign(world.private, claims()))
    assert world.server.calls == 2


def test_unknown_kid_refetches_once_and_a_rotated_key_works(world):
    verify(world, sign(world.private, claims()))
    new_private, new_jwk = make_key("key-2")
    world.server.keys.append(new_jwk)
    world.clock.now += 61                                  # a minute later: refetching for an unknown kid is allowed
    assert verify(world, sign(new_private, claims(), kid="key-2"))
    assert world.server.calls == 2


def test_unknown_kid_cannot_make_us_hammer_the_server(world):
    verify(world, sign(world.private, claims()))
    stranger, _ = make_key("nobody")
    for _ in range(10):
        rejected(world, sign(stranger, claims(), kid="nobody"))
    assert world.server.calls == 1                         # all ten were turned away without asking Supabase again
    world.clock.now += 61
    rejected(world, sign(stranger, claims(), kid="nobody"))
    assert world.server.calls == 2


def test_jwks_outage_is_503_not_401(world):
    world.server.down = True
    rejected(world, sign(world.private, claims()), status=503)


def test_outage_after_a_good_fetch_keeps_using_the_cached_keys(world):
    verify(world, sign(world.private, claims()))
    world.server.down = True
    world.clock.now += 601                                 # cache is stale but the old keys are still better than logging everyone out
    assert verify(world, sign(world.private, claims()))


# ---------------------------------------------------------------- the Authorization header

def test_parse_bearer():
    assert parse_bearer(None) is None
    assert parse_bearer("Bearer abc.def.ghi") == "abc.def.ghi"
    assert parse_bearer("bearer abc") == "abc"
    for bad in ("", "Bearer", "Bearer ", "Basic abc", "Bearer a b", "abc", "Token abc"):
        with pytest.raises(AuthError) as err:
            parse_bearer(bad)
        assert err.value.status_code == 401
