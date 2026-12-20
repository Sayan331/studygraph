"""
me.py - GET /me: who the server thinks you are, and whether you are on the invite list.

Why this file exists:
- StudyGraph launches invite-only: anybody may sign in and read the public sample, but only people whose verified email is on the
  server's ALLOWED_EMAILS list may start work that spends shared quota. The frontend asks this route first, so a person who is not invited sees a plain
  "invite-only for now" card instead of a button that would fail with a 403.
- It answers only about the CALLER and returns nothing secret: their own email as the login provider gave it, whether that email is verified, and one boolean.
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import current_auth_user, is_invited
from app.auth import AuthUser
from app.api.throttle import rate_limit

router = APIRouter(prefix="/me", tags=["me"])


class Me(BaseModel):
    email: str | None
    email_verified: bool
    invited: bool


@router.get("", response_model=Me, dependencies=[Depends(rate_limit("read"))])
async def who_am_i(user: AuthUser = Depends(current_auth_user)) -> Me:
    """401 when not signed in; otherwise the caller's email, whether it is verified, and whether they may start work (the invite list)."""
    return Me(email=user.email, email_verified=user.email_verified, invited=is_invited(user))
