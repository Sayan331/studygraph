"""Ingestion helpers for ledger."""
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
    token = _buying_for.set(str(module_id))
    try:
        yield
    finally:
        _buying_for.reset(token)


def current_module() -> str | None:
    return _buying_for.get()


def check_purchase(*, amount: int, roadmap: int, cycle: int, today: int, limits: Limits) -> None:
    for service, used, cap in (
        ("supadata_credits_for_this_roadmap", roadmap, limits.supadata.credits_per_roadmap),
        ("supadata_credits_for_this_learner_this_month", cycle, limits.per_user.supadata_credits_per_cycle),
        ("supadata_credits_for_this_learner_today", today, limits.supadata.transcripts_per_user_per_day),
    ):
        if used + amount > cap:
            raise BudgetExceeded(service, used, amount, cap)


ZERO_BUDGET_VARIABLE = "STUDYGRAPH_ZERO_BUDGET"


def zero_budget() -> bool:
    return os.environ.get(ZERO_BUDGET_VARIABLE) == "1"


def zero_credits() -> bool:
    return os.environ.get(ZERO_BUDGET_VARIABLE) in ("1", "supadata")


def cycle_start(today: date, reset_day: int) -> date:
    if today.day >= reset_day:
        return today.replace(day=reset_day)
    year, month = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    return date(year, month, reset_day)


def cap_for(service: Service, limits: Limits) -> tuple[int, str]:
    if zero_budget() or (service == "supadata_credits" and zero_credits()):
        return 0, "total"
    if service == "youtube_units":
        return limits.youtube.daily_unit_cap, "day"
    if service == "youtube_searches":
        return limits.youtube.search_daily_cap, "day"
    if service == "web_searches":
        return limits.web_search.monthly_cap, "month"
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

    def __init__(self, inner: Ledger, caps: dict[str, int] | None = None) -> None:
        self._inner = inner
        self._net: dict[str, int] = {}
        self._caps = caps or {}

    def net(self, service: Service) -> int:
        return self._net.get(service, 0)

    async def used(self, service: Service) -> int:
        return await self._inner.used(service)

    async def spend(self, service: Service, amount: int) -> None:
        cap = self._caps.get(service)
        if cap is not None and self._net.get(service, 0) + amount > cap:
            raise BudgetExceeded(f"{service}_for_this_learner", self._net.get(service, 0), amount, cap)     # Check the budget before making a provider request.
        await self._inner.spend(service, amount)
        self._net[service] = self._net.get(service, 0) + amount

    async def refund(self, service: Service, amount: int) -> None:
        await self._inner.refund(service, amount)
        self._net[service] = max(0, self._net.get(service, 0) - amount)


class DbLedger:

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
            today = (await session.execute(text("select current_date"))).scalar()     # Use the database date for quota windows.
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
                # Keep the check and spend under the same lock.
                start = cycle_start(datetime.now(timezone.utc).date(), self.limits.supadata.credit_reset_day)
                roadmap, cycle, today = await quota_repo.recorded_credits(session, self.job_id, datetime(start.year, start.month, start.day, tzinfo=timezone.utc))
                check_purchase(amount=amount, roadmap=roadmap, cycle=cycle, today=today, limits=self.limits)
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
