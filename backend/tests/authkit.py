"""Helpers for signing test login tokens."""
import json
import time
from uuid import uuid4

import jwt

from app.auth import AuthUser
from cryptography.hazmat.primitives.asymmetric import ec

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


def claims(**over):
    base = {"sub": str(uuid4()), "aud": "authenticated", "iss": ISSUER, "role": "authenticated", "email": "a@example.com",
            "exp": int(time.time()) + 3600, "iat": int(time.time())}
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def sign(private, payload, *, kid=KID, alg="ES256"):
    return jwt.encode(payload, private, algorithm=alg, headers={"kid": kid} if kid else {})


def act_as_owner(app, monkeypatch, user_id: str = "user-1"):
    """Build dependencies for a signed-in owner."""
    from app.api import deps
    from app.db import repo

    async def fake_user():
        return user_id

    async def owner_access(session, roadmap_id, uid):
        return repo.RoadmapAccess(is_owner=True, is_sample=False)

    async def fake_auth_user():
        return AuthUser(id=user_id, email="owner@example.com", email_verified=True, dev=True)

    app.dependency_overrides[deps.current_user_id] = fake_user
    app.dependency_overrides[deps.optional_user_id] = fake_user
    app.dependency_overrides[deps.optional_auth_user] = fake_auth_user
    monkeypatch.setattr(repo, "roadmap_access", owner_access)
