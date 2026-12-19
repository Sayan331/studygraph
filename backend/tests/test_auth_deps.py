"""
test_auth_deps.py -: how a request becomes "this user" (app/api/deps.py), with the real dependency code and a fake JWKS.

Checks: no token = anonymous (or 401 where sign-in is required); a valid token = that user; a BAD token is always 401, never quietly anonymous and never
rescued by the dev bypass; the dev bypass works only with APP_ENV=local + ALLOW_DEV_BYPASS + DEV_USER_ID, only without a token, only from the loopback
address; in production DEV_USER_ID alone gives nothing; a key-server outage is 503; /health says which mode is active.
"""
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import deps
from app.auth import JwksCache
from app.settings import Settings
from tests.authkit import Clock, ISSUER, Server, claims, make_key, sign

DEV = "00000000-0000-0000-0000-0000000000de"
BASE = {"database_url": "postgresql://x", "supabase_url": "https://example.supabase.co"}


def settings(**extra) -> Settings:
    return Settings(_env_file=None, **{**BASE, **extra})


@pytest.fixture
def world(monkeypatch):
    for name in ("APP_ENV", "ALLOW_DEV_BYPASS", "DEV_USER_ID"):
        monkeypatch.delenv(name, raising=False)           # importing litellm loads backend/.env into os.environ: a test must never depend on the developer's .env
    private, jwk = make_key()
    server = Server(jwk)
    keys = JwksCache(fetch=server, clock=Clock())
    state = type("S", (), {"settings": settings(), "private": private, "server": server})()
    monkeypatch.setattr(deps, "default_keys", lambda: keys)
    monkeypatch.setattr(deps, "expected_issuer", lambda: ISSUER)
    monkeypatch.setattr(deps, "get_settings", lambda: state.settings)
    app = FastAPI()

    @app.get("/need")
    async def need(user_id: str = Depends(deps.current_user_id)):
        return {"user": user_id}

    @app.get("/maybe")
    async def maybe(user_id: str | None = Depends(deps.optional_user_id)):
        return {"user": user_id}

    state.client = lambda host="127.0.0.1": TestClient(app, client=(host, 50000))
    return state


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_no_token_is_anonymous_or_401(world):
    c = world.client()
    assert c.get("/maybe").json() == {"user": None}
    r = c.get("/need")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_valid_token_is_that_user(world):
    sub = str(uuid4())
    token = sign(world.private, claims(sub=sub))
    c = world.client()
    assert c.get("/need", headers=bearer(token)).json() == {"user": sub}
    assert c.get("/maybe", headers=bearer(token)).json() == {"user": sub}


def test_a_bad_token_is_401_even_on_the_optional_route(world):
    c = world.client()
    expired = sign(world.private, claims(exp=1))
    for token in (expired, "garbage", sign(make_key()[0], claims())):
        assert c.get("/maybe", headers=bearer(token)).status_code == 401
        assert c.get("/need", headers=bearer(token)).status_code == 401
    assert c.get("/maybe", headers={"Authorization": "Basic abc"}).status_code == 401
    assert c.get("/maybe", headers={"Authorization": "Bearer"}).status_code == 401


def test_the_401_does_not_say_why(world):
    r = world.client().get("/need", headers=bearer(sign(world.private, claims(aud="nope"))))
    assert r.json() == {"detail": "Invalid or expired login. Please sign in again."}


def test_key_server_outage_is_503(world):
    world.server.down = True
    r = world.client().get("/need", headers=bearer(sign(world.private, claims())))
    assert r.status_code == 503


# ---------------------------------------------------------------- the dev bypass

def local_bypass(**over):
    return settings(app_env="local", allow_dev_bypass=True, dev_user_id=DEV, **over)


def test_bypass_acts_as_the_dev_user_without_a_token(world):
    world.settings = local_bypass()
    c = world.client()
    assert c.get("/need").json() == {"user": DEV}
    assert c.get("/maybe").json() == {"user": DEV}


def test_a_real_token_always_beats_the_bypass(world):
    world.settings = local_bypass()
    sub = str(uuid4())
    assert world.client().get("/need", headers=bearer(sign(world.private, claims(sub=sub)))).json() == {"user": sub}


def test_a_bad_token_is_not_rescued_by_the_bypass(world):
    world.settings = local_bypass()
    assert world.client().get("/need", headers=bearer("garbage")).status_code == 401


def test_bypass_refuses_non_loopback_callers(world):
    world.settings = local_bypass()
    assert world.client(host="10.1.2.3").get("/need").status_code == 401
    assert world.client(host="203.0.113.9").get("/maybe").json() == {"user": None}
    assert world.client(host="::1").get("/need").json() == {"user": DEV}


def test_dev_user_alone_gives_nothing(world):
    for s in (settings(dev_user_id=DEV), settings(app_env="local", dev_user_id=DEV)):
        world.settings = s
        assert world.client().get("/need").status_code == 401


def test_production_ignores_the_dev_user_completely(world):
    world.settings = settings(app_env="production", dev_user_id=DEV)
    assert world.client().get("/need").status_code == 401
    assert world.client().get("/maybe").json() == {"user": None}


def test_bypass_settings_cannot_be_built_in_production():
    """The same fact, at the root: the server cannot even start (see test_settings_auth.py for the full list)."""
    with pytest.raises(Exception):
        settings(app_env="production", allow_dev_bypass=True, dev_user_id=DEV)


def test_auth_mode_is_reported(world):
    assert deps.auth_mode(settings()) == "jwt"
    assert deps.auth_mode(local_bypass()) == "dev-bypass"
