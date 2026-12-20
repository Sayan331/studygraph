"""
throttle.py - the per-minute rate limits as FastAPI dependencies, one "limit class" per route (.

Why this file exists:
- Every route declares ONE class, so the rule "no route is unlimited" can be tested (tests/test_throttle.py has an inventory like test_route_access.py):
    public : no login needed (/health, /health/db, /models)       -> per client address,  `rate_limits.public_per_ip` a minute
    read   : reads and small writes (lists, progress, the sample)  -> per user (per address when anonymous), `read_per_user`
    job    : starts a job or makes an LLM call                     -> per user, `job_per_user`; also the MAINTENANCE switch (503) lives here
  Each class has its own counter, so polling a job never uses up the budget for starting one.
- The client address is `request.client.host`, nothing else. Behind our reverse proxy uvicorn is started with `--proxy-headers --forwarded-allow-ips <the proxy>`,
  which sets that value from X-Forwarded-For ONLY for requests that really came from the proxy. This file never reads X-Forwarded-For itself, so a visitor
  cannot pick their own address by sending the header (tests/test_throttle.py checks it).
- A limit that is hit answers 429 with a plain sentence and a `Retry-After` header (seconds). The frontend shows the sentence and never retries silently.
- The daily and monthly SPENDING budgets (credits, searches, roadmaps) are a different thing and live in app/quota.py.
"""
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
    """One limiter per class. Built lazily from config/limits.yaml; tests build their own with tiny numbers and a fake clock."""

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
    """Forget every counter (tests call this before each test; `registry` installs one with different numbers)."""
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
    """The dependency for one limit class. It carries `limit_class` so the inventory test can read which class a route has."""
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
