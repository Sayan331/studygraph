"""
test_invite.py - the invite-only rules as plain functions: who is "invited", how ALLOWED_EMAILS is read, how the token's email facts
are read. The same rules through the real HTTP routes are in test_route_access.py (the matrix and the real-token tests).
"""
import asyncio

import pytest

from app.api import deps
from app.auth import AuthUser, JwksCache, verify_token
from app.settings import Settings
from tests.authkit import ISSUER, Clock, Server, claims, make_key, sign

LIST = frozenset({"ann@example.com", "bob@example.com"})
ENV = {"database_url": "postgresql://x", "supabase_url": "https://example.supabase.co"}


@pytest.fixture
def listed(monkeypatch):
    monkeypatch.setattr(deps, "invited_emails", lambda: LIST)


@pytest.mark.parametrize("email", ["ann@example.com", "ANN@Example.COM", " ann@example.com "])
def test_a_verified_listed_email_is_invited_whatever_its_case(listed, email):
    assert deps.is_invited(AuthUser(id="u", email=email, email_verified=True))


def test_an_unverified_email_is_not_invited(listed):
    assert not deps.is_invited(AuthUser(id="u", email="ann@example.com", email_verified=False))


def test_no_email_or_an_unlisted_one_is_not_invited(listed):
    assert not deps.is_invited(AuthUser(id="u", email=None, email_verified=True))
    assert not deps.is_invited(AuthUser(id="u", email="eve@example.com", email_verified=True))
    assert not deps.is_invited(AuthUser(id="u", email="ann@example.com.evil.com", email_verified=True))      # exact match, not a prefix
    assert not deps.is_invited(AuthUser(id="u", email="xann@example.com", email_verified=True))


def test_the_empty_list_invites_nobody(monkeypatch):
    monkeypatch.setattr(deps, "invited_emails", lambda: frozenset())
    assert not deps.is_invited(AuthUser(id="u", email="", email_verified=True))
    assert not deps.is_invited(AuthUser(id="u", email="ann@example.com", email_verified=True))


def test_only_the_local_dev_bypass_skips_the_list(monkeypatch):
    monkeypatch.setattr(deps, "invited_emails", lambda: frozenset())
    assert deps.is_invited(AuthUser(id="u", dev=True))


def test_allowed_emails_setting_is_trimmed_lowercased_and_drops_blanks():
    s = Settings(_env_file=None, allowed_emails=" Ann@Example.com, bob@example.com ,, ", **ENV)
    assert s.allowed_emails_set == {"ann@example.com", "bob@example.com"}
    assert Settings(_env_file=None, **ENV).allowed_emails_set == frozenset()                       # unset = nobody


def _user(**over):
    async def run():
        private, jwk = make_key()
        cache = JwksCache(fetch=Server(jwk), clock=Clock())
        return await verify_token(sign(private, claims(**over)), keys=cache, issuer=ISSUER)
    return asyncio.run(run())


def test_email_verified_is_read_from_user_metadata_only_when_it_is_a_real_true():
    assert _user(email="a@x.com", user_metadata={"email_verified": True}).email_verified is True
    for meta in ({"email_verified": False}, {"email_verified": "true"}, {"email_verified": 1}, {}, None, "x"):
        assert _user(email="a@x.com", user_metadata=meta).email_verified is False, meta
    assert _user(email="a@x.com").email_verified is False
