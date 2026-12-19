"""
deps.py - small helpers shared by the API routers (FastAPI "dependencies"): WHO is calling.

Why this file exists:
- `current_user_id` and `optional_user_id` are the ONE place that says who is calling. They read `Authorization: Bearer <token>`, check the token with
  app/auth.py (Supabase login, verified with the project's public keys) and return the user's UUID as text. No router reads a token itself.
- `current_user_id`: sign-in required (401 otherwise). `optional_user_id`: no token means anonymous (None), used only where the public sample may be read.
  A token that is PRESENT but bad is always 401: it is never treated as anonymous, and the dev bypass never rescues it.
- The local-only dev bypass: when APP_ENV=local and ALLOW_DEV_BYPASS=true, a request WITHOUT a token, coming from the loopback address,
  acts as DEV_USER_ID so the old scripts keep working. In production none of this code path can run: the settings refuse to start with the bypass
  outside local, and with no token the answer is simply "anonymous / 401".
"""
from fastapi import Depends, HTTPException, Request

from app.auth import AuthError, default_keys, expected_issuer, parse_bearer, verify_token
from app.settings import Settings, get_settings

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def auth_mode(settings: Settings) -> str:
    """'dev-bypass' when the local shortcut is on, otherwise 'jwt'. Shown by /health so the shortcut cannot be on unnoticed."""
    return "dev-bypass" if settings.allow_dev_bypass and settings.app_env == "local" else "jwt"


def _http(err: AuthError) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if err.status_code == 401 else None
    return HTTPException(status_code=err.status_code, detail=err.detail, headers=headers)


async def optional_user_id(request: Request) -> str | None:
    """The signed-in user's id, or None for an anonymous caller. A bad token is a 401, never 'anonymous'."""
    try:
        token = parse_bearer(request.headers.get("authorization"))
        if token is not None:
            return (await verify_token(token, keys=default_keys(), issuer=expected_issuer())).id
    except AuthError as err:
        raise _http(err) from None
    settings = get_settings()
    host = request.client.host if request.client else ""
    if auth_mode(settings) == "dev-bypass" and settings.dev_user_id and host in LOOPBACK:
        return settings.dev_user_id
    return None


async def current_user_id(user_id: str | None = Depends(optional_user_id)) -> str:
    """The signed-in user's id; 401 if nobody is signed in."""
    if user_id is None:
        raise HTTPException(status_code=401, detail="Please sign in.", headers={"WWW-Authenticate": "Bearer"})
    return user_id
