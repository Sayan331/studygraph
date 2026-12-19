"""
timing.py - the sentence the path view shows next to a concept's time (pure function).

Why this file exists: a step has TWO numbers that must not be confused: `watch_minutes` (the video we chose) and `est_minutes` (the
architect's estimate for learning the whole concept, including practice and interview questions). Showing only the video length would look
like the concept takes 5 minutes. The label says what the difference is.
"""


def _fmt(minutes: float) -> str:
    return f"{minutes:.1f}".rstrip("0").rstrip(".")


def time_note(watch_minutes: float, est_minutes: int | None, gap: bool) -> str:
    if gap:
        base = "No video found yet for this concept"
        return f"{base}; estimated {est_minutes} min in total, all of it practice and reading." if est_minutes else f"{base}."
    video = f"{_fmt(watch_minutes)} min of video"
    if est_minutes is None:
        return f"{video}; the rest of the time is practice and interview questions."
    if watch_minutes >= est_minutes:
        return f"{video} (the estimate for the whole concept is {est_minutes} min)."
    return f"{video} in an estimated {est_minutes} min; the rest is practice and interview questions."
