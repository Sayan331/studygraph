"""API helpers for me."""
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
