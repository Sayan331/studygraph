"""Enforce per-user spending limits."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import quota_repo
from app.db.quota_repo import Usage
from app.ingestion.ledger import cycle_start
from app.settings import get_settings
from app.limits import Limits, get_limits

SPENDS: dict[str, tuple[bool, bool, bool]] = {
    "roadmap": (False, False, False),
    "retry": (False, False, False),
    "build_path": (False, False, False),
    "resolve_module": (True, False, False),
    "fill_gaps": (True, True, True),
    "regenerate_node": (True, True, True),
    "run_roadmap": (True, True, True),
    "project_questions": (False, False, False),
    "build_stages": (False, False, False),
    "write_notes": (False, False, False),
}
BUILDS = {"roadmap", "retry", "build_stages"}
QUESTION_KINDS = {"project_questions", "write_notes"}
COUNTS_AS_JOB = {"resolve_module", "build_path", "fill_gaps", "run_roadmap", "regenerate_node", "build_stages"}
COUNTS_AS_GENERATE = {"roadmap", "retry"}


@dataclass(frozen=True)
class Refusal:
    message: str
    retry_after_seconds: int


def seconds_to_utc_midnight(now: datetime) -> int:
    nxt = (now.astimezone(timezone.utc) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((nxt - now).total_seconds()))


def next_cycle_reset(today: date, reset_day: int) -> date:
    start = cycle_start(today, reset_day)
    year, month = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    return date(year, month, reset_day)


def _in(seconds: int) -> str:
    hours = round(seconds / 3600)
    return "in under an hour" if seconds < 3600 else f"in about {hours} hour{'s' if hours != 1 else ''}"


def decide(kind: str, usage: Usage, limits: Limits, now: datetime) -> Refusal | None:
    if kind not in SPENDS:
        raise ValueError(f"unknown kind of work: {kind}")
    q = limits.per_user
    tomorrow = seconds_to_utc_midnight(now)
    running = usage.running_jobs - (0 if kind in BUILDS else usage.running_builds)
    if running >= q.running_jobs:
        return Refusal("You already have a job running. Wait for it to finish (it shows in your roadmap), then start the next one.", 60)
    if kind == "roadmap" and usage.roadmaps_today >= q.roadmaps_per_day:
        return Refusal(f"You have already made {q.roadmaps_per_day} roadmaps today, which is the daily limit. The limit resets {_in(tomorrow)}.", tomorrow)
    if kind in COUNTS_AS_GENERATE and usage.generates_today >= q.generate_jobs_per_day:
        return Refusal(f"You have already started {q.generate_jobs_per_day} roadmap-building attempts today (retries count), which is the daily limit. "
                       f"The limit resets {_in(tomorrow)}.", tomorrow)
    if kind in COUNTS_AS_JOB and usage.jobs_today >= q.jobs_per_day:
        return Refusal(f"You have already started {q.jobs_per_day} jobs today, which is the daily limit. The limit resets {_in(tomorrow)}.", tomorrow)
    if kind in QUESTION_KINDS and usage.question_jobs_today >= q.question_jobs_per_day:
        return Refusal(f"You have already started {q.question_jobs_per_day} notes or project question jobs today, which is the daily limit. "
                       f"The limit resets {_in(tomorrow)}.", tomorrow)
    credits, web, searches = SPENDS[kind]
    if credits and usage.credits_this_cycle >= q.supadata_credits_per_cycle:
        reset = next_cycle_reset(now.astimezone(timezone.utc).date(), limits.supadata.credit_reset_day)
        return Refusal(f"You have used your {q.supadata_credits_per_cycle} transcript credits for this month. They reset on {reset.strftime('%d %b %Y').lstrip('0')}. "
                       "Videos already in the library still work, and you can keep reading and ticking off concepts.", max(1, int((datetime(reset.year, reset.month, reset.day, tzinfo=timezone.utc) - now).total_seconds())))
    if web and usage.web_searches_today >= q.web_searches_per_day:
        return Refusal(f"You have used your {q.web_searches_per_day} web searches for today. The limit resets {_in(tomorrow)}.", tomorrow)
    if searches and usage.youtube_searches_today >= q.youtube_searches_per_day:
        return Refusal(f"You have used your {q.youtube_searches_per_day} YouTube searches for today. The limit resets {_in(tomorrow)}.", tomorrow)
    return None


def refusal_error(refusal: Refusal) -> HTTPException:
    return HTTPException(status_code=429, detail=refusal.message, headers={"Retry-After": str(refusal.retry_after_seconds)})


def stuck_minutes() -> int:
    return max(get_limits().per_user.stuck_after_minutes, get_settings().planning_deadline_seconds // 60 + 5)


async def admit(session: AsyncSession, user_id: str, kind: str) -> None:
    limits = get_limits()
    now = datetime.now(timezone.utc)
    await quota_repo.lock_user(session, user_id)
    start = datetime.combine(cycle_start(now.date(), limits.supadata.credit_reset_day), datetime.min.time(), tzinfo=timezone.utc)
    usage = await quota_repo.usage_of(session, user_id, start, stuck_minutes())
    refusal = decide(kind, usage, limits, now)
    if refusal is not None:
        raise refusal_error(refusal)
