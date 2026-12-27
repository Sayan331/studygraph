"""
ledger.py - counts every unit of a shared, limited quota BEFORE it is spent, and refuses at the cap.

Why this file exists:
- Two free quotas are shared by every user and are the project's scarcest resources: YouTube Data API units
  (10,000 a day) and Supadata transcript credits (100 in total, or per month: unconfirmed).
  `spend()` is called before each billable request; if the cap would be exceeded it raises `BudgetExceeded` and
  the request is never made. `refund()` gives units back when a provider says it did not charge (a 5xx).
- Caps come from config/limits.yaml. The database ledger is the table `api_usage` (migration 006).
- `MemoryLedger` has the same behaviour without a database, for tests.

Things a beginner may find surprising:
- "Check, then add" is two steps, so two jobs could both pass the check. The database version takes a lock
  (pg_advisory_xact_lock) around both steps, so the cap really holds when jobs run at the same time.
- A transcript credit is also written onto the JOB that bought it, in the same transaction as the global ledger. So the per-roadmap and
  per-learner limits see it even if the job later fails or the process is killed, and a retry (a new job) never counts it again.
"""
import os
from collections.abc import Callable, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timezone
from uuid import UUID
from typing import Literal, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import quota_repo
from app.limits import Limits, get_limits

Service = Literal["youtube_units", "supadata_credits", "youtube_searches", "web_searches"]


class BudgetExceeded(Exception):
    """A quota cap would be crossed; nothing was spent."""

    def __init__(self, service: str, used: int, wanted: int, cap: int) -> None:
        super().__init__(f"The {service} budget is used up ({used} of {cap} spent, {wanted} more needed).")
        self.service, self.used, self.wanted, self.cap = service, used, wanted, cap


class Ledger(Protocol):
    async def spend(self, service: Service, amount: int) -> None: ...
    async def refund(self, service: Service, amount: int) -> None: ...
    async def used(self, service: Service) -> int: ...


_buying_for: ContextVar[str | None] = ContextVar("buying_for", default=None)


@contextmanager
def buying_for(module_id: str) -> Iterator[None]:
    """Credits bought inside this block belong to `module_id`: each module may only use its own share of the roadmap's credits."""
    token = _buying_for.set(str(module_id))
    try:
        yield
    finally:
        _buying_for.reset(token)


def current_module() -> str | None:
    return _buying_for.get()


def roadmap_credit_cap(limits: Limits, subjects: int) -> int:
    """The transcript credits one roadmap may spend: more when it has many subjects."""
    s = limits.supadata
    return s.credits_per_large_roadmap if subjects >= s.large_roadmap_subjects else s.credits_per_roadmap


def check_purchase(*, amount: int, roadmap: int, cycle: int, today: int, limits: Limits, subjects: int = 1) -> None:
    """Raise BudgetExceeded if buying `amount` more transcript credits would pass the roadmap's cap or one of this learner's two caps.
    The three numbers are what is ALREADY recorded on job rows. A pure function, so the real ledger and the test one cannot disagree."""
    for service, used, cap in (
        ("supadata_credits_for_this_roadmap", roadmap, roadmap_credit_cap(limits, subjects)),
        ("supadata_credits_for_this_learner_this_month", cycle, limits.per_user.supadata_credits_per_cycle),
        ("supadata_credits_for_this_learner_today", today, limits.supadata.transcripts_per_user_per_day),
    ):
        if used + amount > cap:
            raise BudgetExceeded(service, used, amount, cap)


ZERO_BUDGET_VARIABLE = "STUDYGRAPH_ZERO_BUDGET"


def zero_budget() -> bool:
    """True when the server was started with STUDYGRAPH_ZERO_BUDGET=1: a proof run that must spend NOTHING. Every YouTube unit,
    every Supadata credit and every LLM judge call is then refused with a clear error, so a cache that does not work fails
    loudly instead of spending quota."""
    return os.environ.get(ZERO_BUDGET_VARIABLE) == "1"


def zero_credits() -> bool:
    """True for STUDYGRAPH_ZERO_BUDGET=1 or =supadata. The value `supadata` blocks only Supadata credits (YouTube units and
    LLM calls still work): for a run that must never buy a transcript, whatever the funnel decides."""
    return os.environ.get(ZERO_BUDGET_VARIABLE) in ("1", "supadata")


def cycle_start(today: date, reset_day: int) -> date:
    """First day of the billing cycle that contains `today` when the cycle restarts on `reset_day` of every month.
    Only a date filter: no ledger row is ever changed, so credits spent this cycle keep counting."""
    if today.day >= reset_day:
        return today.replace(day=reset_day)
    year, month = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    return date(year, month, reset_day)


def cap_for(service: Service, limits: Limits) -> tuple[int, str]:
    """(cap, period) for a service; period is 'day', 'month' (calendar), 'cycle' (billing cycle from `credit_reset_day`) or 'total'. Zero budget mode makes every cap 0."""
    if zero_budget() or (service == "supadata_credits" and zero_credits()):
        return 0, "total"
    if service == "youtube_units":
        return limits.youtube.daily_unit_cap, "day"
    if service == "youtube_searches":
        return limits.youtube.search_daily_cap, "day"             # search.list calls; each also costs 100 youtube_units
    if service == "web_searches":
        return limits.web_search.monthly_cap, "month"             # Tavily / Serper queries
    return limits.supadata.credit_cap, "cycle" if limits.supadata.credit_cap_period == "monthly" else "total"


class MemoryLedger:
    """Same rules, kept in a dict (one pretend day/month), for tests."""

    def __init__(self, limits: Limits | None = None) -> None:
        self.limits = limits or get_limits()
        self.amounts: dict[str, int] = {}

    async def used(self, service: Service) -> int:
        return self.amounts.get(service, 0)

    async def spend(self, service: Service, amount: int) -> None:
        cap, _ = cap_for(service, self.limits)
        used = self.amounts.get(service, 0)
        if used + amount > cap:
            raise BudgetExceeded(service, used, amount, cap)
        self.amounts[service] = used + amount

    async def refund(self, service: Service, amount: int) -> None:
        self.amounts[service] = max(0, self.amounts.get(service, 0) - amount)


class CountingLedger:
    """Wraps another ledger and remembers what THIS caller spent (spends minus refunds), per service.

    Why: the shared ledger is global, so "used now minus used before" would also include other learners' searches that ran at the same time.
    A job that must save its own spend in its `counts` (the per-learner quota reads it) passes its search provider one of these.
    `caps` gives that caller a ceiling of its own (the learner's remaining daily web searches): a spend over it raises BudgetExceeded, which the
    market analyst already treats as "skip the search".
    """

    def __init__(self, inner: Ledger, caps: dict[str, int] | None = None) -> None:
        self._inner = inner
        self._net: dict[str, int] = {}
        self._caps = caps or {}          # optional per-caller ceilings, e.g. what is left of one learner's daily web searches

    def net(self, service: Service) -> int:
        return self._net.get(service, 0)

    async def used(self, service: Service) -> int:
        return await self._inner.used(service)

    async def spend(self, service: Service, amount: int) -> None:
        cap = self._caps.get(service)
        if cap is not None and self._net.get(service, 0) + amount > cap:
            raise BudgetExceeded(f"{service}_for_this_learner", self._net.get(service, 0), amount, cap)     # nothing is sent to the provider
        await self._inner.spend(service, amount)             # raises BudgetExceeded first: nothing is counted for a refused spend
        self._net[service] = self._net.get(service, 0) + amount

    async def refund(self, service: Service, amount: int) -> None:
        await self._inner.refund(service, amount)
        self._net[service] = max(0, self._net.get(service, 0) - amount)


class DbLedger:
    """The api_usage table. Every call is its own short transaction on a session from `session_factory`.
    With `job_id`, transcript credits are also recorded on that job's row (see the note at the top of the file)."""

    def __init__(self, session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]], limits: Limits | None = None,
                 job_id: UUID | None = None) -> None:
        self.session_factory = session_factory
        self.limits = limits or get_limits()
        self.job_id = str(job_id) if job_id else None

    _SUM = {
        "day": "day = current_date",
        "month": "day >= date_trunc('month', current_date)::date",
        "cycle": "day >= :cycle_start",
        "total": "true",
    }

    async def _used(self, session: AsyncSession, service: Service) -> int:
        _, period = cap_for(service, self.limits)
        params: dict = {"s": service}
        if period == "cycle":
            today = (await session.execute(text("select current_date"))).scalar()     # the database's own date, like api_usage.day
            params["cycle_start"] = cycle_start(today, self.limits.supadata.credit_reset_day)
        row = await session.execute(
            text(f"select coalesce(sum(amount), 0) from api_usage where service = :s and {self._SUM[period]}"), params)
        return int(row.scalar())

    async def used(self, service: Service) -> int:
        async with self.session_factory() as session:
            return await self._used(session, service)

    async def spend(self, service: Service, amount: int) -> None:
        cap, _ = cap_for(service, self.limits)
        async with self.session_factory() as session, session.begin():
            await session.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"ledger:{service}"})
            used = await self._used(session, service)
            if used + amount > cap:
                raise BudgetExceeded(service, used, amount, cap)
            if service == "supadata_credits" and self.job_id:
                # still under the ledger lock, so two jobs cannot both take the last credit of a roadmap or a learner
                start = cycle_start(datetime.now(timezone.utc).date(), self.limits.supadata.credit_reset_day)
                roadmap, cycle, today = await quota_repo.recorded_credits(session, self.job_id, datetime(start.year, start.month, start.day, tzinfo=timezone.utc))
                subjects = await quota_repo.subjects_of_job(session, self.job_id)
                check_purchase(amount=amount, roadmap=roadmap, cycle=cycle, today=today, limits=self.limits, subjects=subjects)
                await quota_repo.record_job_credits(session, self.job_id, amount, current_module())
            await session.execute(
                text("""insert into api_usage (day, service, amount) values (current_date, :s, :n)
                        on conflict (day, service) do update set amount = api_usage.amount + excluded.amount"""),
                {"s": service, "n": amount})

    async def refund(self, service: Service, amount: int) -> None:
        async with self.session_factory() as session, session.begin():
            await session.execute(
                text("update api_usage set amount = greatest(0, amount - :n) where day = current_date and service = :s"),
                {"s": service, "n": amount})
            if service == "supadata_credits" and self.job_id:
                await quota_repo.record_job_credits(session, self.job_id, -amount, current_module())
