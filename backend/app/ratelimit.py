"""
ratelimit.py - a small in-memory "N requests per minute per key" limiter (.

Why this file exists:
- The YouTube, Supadata and Tavily quotas are shared and belong to the maintainer, and one script or one stuck browser tab can fire hundreds of requests a minute.
  Daily budgets stop spending (see quota.py); this stops BURSTS, cheaply, before any database or LLM work starts.
- It is a sliding window: a key may make `max_events` requests in any `window_seconds` stretch. When it is over, `hit` says how many seconds until the oldest
  request leaves the window, which becomes the `Retry-After` header.
- It lives in the process's memory on purpose: the production server runs ONE uvicorn worker, a restart clearing the counters is harmless for a per-minute
  limit, and nothing here needs a database or a new dependency. (If we ever run two workers, each would allow its own limit: then move it to Redis.)
- The clock is a parameter so tests do not wait. Idle keys are forgotten, so a flood of different keys cannot grow the memory without bound.
"""
import time
from collections import deque
from collections.abc import Callable


class SlidingWindowLimiter:
    def __init__(self, max_events: int, window_seconds: float = 60.0, clock: Callable[[], float] = time.monotonic, max_keys: int = 50_000) -> None:
        if max_events < 1 or window_seconds <= 0:
            raise ValueError("a limiter needs max_events >= 1 and a positive window")
        self.max_events, self.window, self._clock, self._max_keys = max_events, window_seconds, clock, max_keys
        self._events: dict[str, deque[float]] = {}

    def hit(self, key: str) -> float:
        """Count one request from `key`. Returns 0.0 if it is allowed, or the seconds to wait (> 0) if the key is over its limit (the request is NOT counted)."""
        now = self._clock()
        events = self._events.setdefault(key, deque())
        while events and now - events[0] >= self.window:
            events.popleft()
        if len(events) >= self.max_events:
            return max(self.window - (now - events[0]), 0.001)
        events.append(now)
        if len(self._events) > self._max_keys:
            self._forget_idle(now)
        return 0.0

    def _forget_idle(self, now: float) -> None:
        """Drop keys whose newest request is already out of the window (they would start from zero anyway)."""
        for key in [k for k, e in self._events.items() if not e or now - e[-1] >= self.window]:
            del self._events[key]
