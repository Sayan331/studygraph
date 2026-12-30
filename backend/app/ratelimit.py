"""Enforce in-memory request rate limits."""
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
        for key in [k for k, e in self._events.items() if not e or now - e[-1] >= self.window]:
            del self._events[key]
