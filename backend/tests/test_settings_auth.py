"""
test_settings_auth.py -: the auth-related settings and the lock on the dev bypass.

Checks: APP_ENV defaults to production (forgetting it is the safe mistake); ALLOW_DEV_BYPASS makes the server REFUSE to start unless
APP_ENV=local and DEV_USER_ID is set; SUPABASE_SECRET_KEY is optional (nothing uses it); a typo in APP_ENV is rejected, not treated as local.
Settings are built from explicit values with `_env_file=None`, so the developer's real .env cannot change the outcome.
"""
import pytest
from pydantic import ValidationError

from app.settings import Settings

BASE = {"database_url": "postgresql://x", "supabase_url": "https://example.supabase.co"}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("APP_ENV", "ALLOW_DEV_BYPASS", "DEV_USER_ID", "SUPABASE_SECRET_KEY", "DATABASE_URL", "SUPABASE_URL"):
        monkeypatch.delenv(name, raising=False)


def make(**extra) -> Settings:
    return Settings(_env_file=None, **{**BASE, **extra})


def test_defaults_are_the_safe_ones():
    s = make()
    assert s.app_env == "production" and s.allow_dev_bypass is False
    assert s.supabase_secret_key == ""                 # optional now: nothing reads it


def test_bypass_is_refused_outside_local():
    with pytest.raises(ValidationError, match="ALLOW_DEV_BYPASS"):
        make(allow_dev_bypass=True, dev_user_id="00000000-0000-0000-0000-000000000001")                      # APP_ENV defaults to production
    with pytest.raises(ValidationError, match="APP_ENV=local"):
        make(app_env="production", allow_dev_bypass=True, dev_user_id="00000000-0000-0000-0000-000000000001")


def test_bypass_needs_a_dev_user():
    with pytest.raises(ValidationError, match="DEV_USER_ID"):
        make(app_env="local", allow_dev_bypass=True)


def test_bypass_works_locally_with_a_dev_user():
    s = make(app_env="local", allow_dev_bypass=True, dev_user_id="00000000-0000-0000-0000-000000000001")
    assert s.allow_dev_bypass is True and s.app_env == "local"


def test_dev_user_alone_never_enables_anything():
    s = make(dev_user_id="00000000-0000-0000-0000-000000000001")                # scripts read DEV_USER_ID; that must not turn the bypass on
    assert s.allow_dev_bypass is False


def test_values_come_from_the_environment_too(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ALLOW_DEV_BYPASS", "true")
    monkeypatch.setenv("DEV_USER_ID", "00000000-0000-0000-0000-000000000001")
    with pytest.raises(ValidationError):
        make()


def test_a_typo_in_app_env_is_rejected():
    for bad in ("Local ", "dev", "staging", ""):
        with pytest.raises(ValidationError):
            make(app_env=bad)


def test_a_startup_error_never_echoes_the_settings():
    """pydantic normally prints `input_value=...` (the whole settings dict, truncated). With the database URL and keys in there, that is a leak waiting to happen."""
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None, database_url="postgresql://user:SECRET-PASSWORD@host/db", supabase_url="https://x.supabase.co", allow_dev_bypass=True)
    text = str(caught.value)
    assert "SECRET-PASSWORD" not in text and "input_value" not in text
