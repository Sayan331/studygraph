"""
test_gateway_quota.py - tests for how the gateway reacts to rate-limit errors.

Why: a daily-quota 429 must stop at once (kind "quota_exhausted"), while a short rate limit or
a 429 without a hint must still be retried. No network: `_call_once` is replaced by a fake.
"""
import asyncio

import pytest

from app.llm import gateway
from app.llm.gateway import LLMError, describe_wait, retry_hint_seconds


def test_retry_hint_parses_gemini_json_and_prose():
    assert retry_hint_seconds('"retryDelay": "41403s"') == 41403
    assert retry_hint_seconds("Please retry in 4.2s.") == 4.2
    assert retry_hint_seconds("some other error") is None


def test_describe_wait():
    assert describe_wait(41403) == "about 12 h"
    assert describe_wait(600) == "about 10 min"
    assert describe_wait(30) == "about 30 s"


def _run_with_fake(monkeypatch, errors, patience="background"):
    """Call _call_with_retries where each call raises the next error (or succeeds when none left)."""
    calls = {"n": 0}
    sleeps: list[float] = []

    async def fake_once(**_call):
        calls["n"] += 1
        if errors:
            raise errors.pop(0)
        return "ok"

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(gateway, "_call_once", fake_once)
    monkeypatch.setattr(gateway.asyncio, "sleep", fake_sleep)
    return calls, sleeps, lambda: asyncio.run(gateway._call_with_retries(patience=patience))


def test_daily_quota_stops_immediately(monkeypatch):
    calls, sleeps, run = _run_with_fake(monkeypatch, [LLMError("x", "rate_limit", retry_after=41403)] * 5)
    with pytest.raises(LLMError) as info:
        run()
    assert info.value.kind == "quota_exhausted"
    assert "daily quota" in str(info.value) and "12 h" in str(info.value)
    assert calls["n"] == 1 and sleeps == []


def test_short_rate_limit_is_still_retried(monkeypatch):
    calls, sleeps, run = _run_with_fake(monkeypatch, [LLMError("x", "rate_limit", retry_after=20)])
    assert run() == "ok"
    assert calls["n"] == 2 and sleeps == [5]


def test_rate_limit_without_hint_is_still_retried(monkeypatch):
    calls, _sleeps, run = _run_with_fake(monkeypatch, [LLMError("x", "rate_limit")])
    assert run() == "ok" and calls["n"] == 2


def test_interactive_gives_up_on_a_30s_wait(monkeypatch):
    calls, _sleeps, run = _run_with_fake(
        monkeypatch, [LLMError("x", "rate_limit", retry_after=30)], patience="interactive")
    with pytest.raises(LLMError) as info:
        run()
    assert info.value.kind == "quota_exhausted" and calls["n"] == 1


def test_quota_exhausted_triggers_cheap_fallback(monkeypatch):
    seen: list[str] = []

    async def fake_retries(*, model, **_call):
        seen.append(model)
        if len(seen) == 1:
            raise LLMError("daily", "quota_exhausted", retry_after=41403)
        return gateway.LLMResult(text="hi", model=model, tokens_in=1, tokens_out=1, seconds=0.1)

    monkeypatch.setattr(gateway, "_call_with_retries", fake_retries)
    result = asyncio.run(gateway.complete(
        provider="gemini", api_key="k", messages=[], tier="strong", fallback_to_cheap=True))
    assert result.fallback_used and len(seen) == 2 and seen[0] != seen[1]
