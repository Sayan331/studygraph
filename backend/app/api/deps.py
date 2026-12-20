"""
deps.py - small helpers shared by the API routers (FastAPI "dependencies"): WHO is calling.

Why this file exists:
- `current_user_id` and `optional_user_id` are the ONE place that says who is calling. They read `Authorization: Bearer <token>`, check the token with
  app/auth.py (Supabase login, verified with the project's public keys) and return the user's UUID as text. No router reads a token itself.
- `current_user_id`: sign-in required (401 otherwise). `optional_user_id`: no token means anonymous (None), used only where the public sample may be read.
  A token that is PRESENT but bad is always 401: it is never treated as anonymous, and the dev bypass never rescues it.
- `invited_user_id` (invite-only launch): like `current_user_id`, but the caller's VERIFIED email must be on the ALLOWED_EMAILS list (the empty list
  invites nobody); otherwise 403. Every route that starts work or spends quota uses it; reading the sample and your own roadmaps does not.
- The local-only dev bypass: when APP_ENV=local and ALLOW_DEV_BYPASS=true, a request WITHOUT a token, coming from the loopback address,
  acts as DEV_USER_ID so the old scripts keep working. In production none of this code path can run: the settings refuse to start with the bypass
  outside local, and with no token the answer is simply "anonymous / 401".
"""
from fastapi import Depends, HTTPException, Request

from app.auth import AuthError, AuthUser, default_keys, expected_issuer, parse_bearer, verify_token
from app.settings import Settings, get_settings

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def auth_mode(settings: Settings) -> str:
    """'dev-bypass' when the local shortcut is on, otherwise 'jwt'. Shown by /health so the shortcut cannot be on unnoticed."""
    return "dev-bypass" if settings.allow_dev_bypass and settings.app_env == "local" else "jwt"


def _http(err: AuthError) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if err.status_code == 401 else None
    return HTTPException(status_code=err.status_code, detail=err.detail, headers=headers)


INVITE_ONLY = "StudyGraph is invite-only for now. You can still look at the sample roadmap; ask the owner to add your email address to build your own."


def invited_emails() -> frozenset[str]:
    """The lower-cased ALLOWED_EMAILS list (a function so tests can replace it)."""
    return get_settings().allowed_emails_set


def is_invited(user: AuthUser) -> bool:
    """The local dev bypass is always invited. Anyone else needs a VERIFIED email that is on the list (empty list = nobody)."""
    if user.dev:
        return True
    return bool(user.email_verified and user.email and user.email.strip().lower() in invited_emails())


async def optional_auth_user(request: Request) -> AuthUser | None:
    """Who is calling, with the facts the token carries (email, verified), or None for an anonymous caller. A bad token is a 401, never 'anonymous'."""
    try:
        token = parse_bearer(request.headers.get("authorization"))
        if token is not None:
            return await verify_token(token, keys=default_keys(), issuer=expected_issuer())
    except AuthError as err:
        raise _http(err) from None
    settings = get_settings()
    host = request.client.host if request.client else ""
    if auth_mode(settings) == "dev-bypass" and settings.dev_user_id and host in LOOPBACK:
        return AuthUser(id=settings.dev_user_id, dev=True)
    return None


async def optional_user_id(user: AuthUser | None = Depends(optional_auth_user)) -> str | None:
    """The signed-in user's id, or None for an anonymous caller."""
    return None if user is None else user.id


async def current_auth_user(user: AuthUser | None = Depends(optional_auth_user)) -> AuthUser:
    """The signed-in caller with their token facts; 401 if nobody is signed in."""
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in.", headers={"WWW-Authenticate": "Bearer"})
    return user


async def current_user_id(user_id: str | None = Depends(optional_user_id)) -> str:
    """The signed-in user's id; 401 if nobody is signed in."""
    if user_id is None:
        raise HTTPException(status_code=401, detail="Please sign in.", headers={"WWW-Authenticate": "Bearer"})
    return user_id


async def invited_user_id(user_id: str = Depends(current_user_id), user: AuthUser | None = Depends(optional_auth_user)) -> str:
    """The signed-in user's id if they are invited (401 if not signed in, 403 if signed in but not on the list). Fails closed: if the token facts
    are missing or belong to somebody else, the answer is 403."""
    if user is None or user.id != user_id or not is_invited(user):
        raise HTTPException(status_code=403, detail=INVITE_ONLY)
    return user_id
