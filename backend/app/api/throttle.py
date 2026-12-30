"""API helpers for throttle."""
import math
import time
from typing import Literal

from fastapi import Depends, HTTPException, Request

from app.api.deps import current_user_id, optional_user_id
from app.limits import RateLimits, get_limits
from app.ratelimit import SlidingWindowLimiter
from app.settings import get_settings

Kind = Literal["public", "read", "job"]
MAINTENANCE = "StudyGraph is paused for maintenance. The sample and your saved roadmaps can still be read; please try again later."


class Registry:

    def __init__(self, limits: RateLimits, clock=time.monotonic) -> None:
        self.limiters: dict[str, SlidingWindowLimiter] = {
            "public": SlidingWindowLimiter(limits.public_per_ip, clock=clock),
            "read": SlidingWindowLimiter(limits.read_per_user, clock=clock),
            "job": SlidingWindowLimiter(limits.job_per_user, clock=clock),
        }


_registry: Registry | None = None


def get_registry() -> Registry:
    global _registry
    if _registry is None:
        _registry = Registry(get_limits().rate_limits)
    return _registry


def reset_registry(registry: Registry | None = None) -> None:
    global _registry
    _registry = registry


def _too_many(kind: str, wait: float) -> HTTPException:
    seconds = max(1, math.ceil(wait))
    what = "Too many requests" if kind != "job" else "You are starting work too fast"
    return HTTPException(status_code=429, detail=f"{what}. Please try again in {seconds} second{'s' if seconds != 1 else ''}.", headers={"Retry-After": str(seconds)})


def _address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check(kind: str, key: str) -> None:
    wait = get_registry().limiters[kind].hit(key)
    if wait > 0:
        raise _too_many(kind, wait)


def rate_limit(kind: Kind):
    if kind == "public":
        async def limit(request: Request) -> None:
            _check("public", f"ip:{_address(request)}")
    elif kind == "read":
        async def limit(request: Request, user_id: str | None = Depends(optional_user_id)) -> None:
            _check("read", f"u:{user_id}" if user_id else f"ip:{_address(request)}")
    else:
        async def limit(request: Request, user_id: str = Depends(current_user_id)) -> None:
            if get_settings().maintenance:
                raise HTTPException(status_code=503, detail=MAINTENANCE, headers={"Retry-After": "300"})
            _check("job", f"u:{user_id}")
    limit.limit_class = kind  # type: ignore[attr-defined]
    return limit
