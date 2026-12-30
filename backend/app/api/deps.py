"""API helpers for deps."""
from fastapi import Depends, HTTPException, Request

from app.auth import AuthError, AuthUser, default_keys, expected_issuer, parse_bearer, verify_token
from app.settings import Settings, get_settings

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def auth_mode(settings: Settings) -> str:
    return "dev-bypass" if settings.allow_dev_bypass and settings.app_env == "local" else "jwt"


def _http(err: AuthError) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if err.status_code == 401 else None
    return HTTPException(status_code=err.status_code, detail=err.detail, headers=headers)


INVITE_ONLY = "This app is invite-only for now. Ask the site admin to add your email."


def invited_emails() -> frozenset[str]:
    return get_settings().allowed_emails_set


def is_invited(user: AuthUser) -> bool:
    if user.dev:
        return True
    return bool(user.email_verified and user.email and user.email.strip().lower() in invited_emails())


async def optional_auth_user(request: Request) -> AuthUser | None:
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
    return None if user is None else user.id


async def current_auth_user(user: AuthUser | None = Depends(optional_auth_user)) -> AuthUser:
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in.", headers={"WWW-Authenticate": "Bearer"})
    return user


async def current_user_id(user_id: str | None = Depends(optional_user_id)) -> str:
    if user_id is None:
        raise HTTPException(status_code=401, detail="Please sign in.", headers={"WWW-Authenticate": "Bearer"})
    return user_id


async def invited_user_id(user_id: str = Depends(current_user_id), user: AuthUser | None = Depends(optional_auth_user)) -> str:
    if user is None or user.id != user_id or not is_invited(user):
        raise HTTPException(status_code=403, detail=INVITE_ONLY)
    return user_id
