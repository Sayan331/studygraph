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
    """Run retries against a sequence of fake provider errors."""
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
        provider="gemini", api_key="k", messages=[], tier="strong", model_override=gateway.GEMINI_HELIUM_BACKUP, fallback_to_cheap=True))
    assert result.fallback_used and seen == [gateway.GEMINI_HELIUM_BACKUP, gateway.load_models()["gemini"]["cheap"]]


def test_matching_tiers_stop_after_the_normal_retries(monkeypatch, same_tiers):
    seen = []

    async def request(**call):
        seen.append(call["model"])
        raise LLMError("busy", "unavailable")

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(gateway, "_request", request)
    monkeypatch.setattr(gateway.asyncio, "sleep", no_wait)
    with pytest.raises(LLMError, match="busy"):
        asyncio.run(gateway.complete(provider="gemini", api_key="k", messages=[], tier="strong", fallback_to_cheap=True))
    assert seen == ["gemini/gemini-3.5-flash-lite"] * (1 + len(gateway.BACKOFF_SECONDS["interactive"]))


def test_a_failed_backup_is_not_retried_as_the_cheap_model(monkeypatch, helium):
    seen = []

    async def request(**call):
        seen.append(call["model"])
        raise LLMError("daily", "quota_exhausted")

    monkeypatch.setattr(gateway, "_request", request)
    token = gateway.llm_overrides.set(gateway.LLMOverrides(cheap_model=gateway.GEMINI_HELIUM_BACKUP))
    try:
        with pytest.raises(LLMError, match="daily"):
            asyncio.run(gateway.complete(provider="gemini", api_key="k", messages=[], tier="strong", fallback_to_cheap=True))
    finally:
        gateway.llm_overrides.reset(token)
    assert seen == [gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP]


def _complete_gemini_with_outcomes(monkeypatch, outcomes):
    seen = []

    async def request(**call):
        model = call["model"]
        seen.append(model)
        answers = outcomes.get(model, [])
        outcome = answers.pop(0) if answers else None
        if isinstance(outcome, LLMError):
            raise outcome
        return gateway.LLMResult(text="ok", model=model, tokens_in=1, tokens_out=1, seconds=0.1)

    monkeypatch.setattr(gateway, "_request", request)
    result = asyncio.run(gateway.complete(provider="gemini", api_key="k", messages=[], tier="strong", fallback_to_cheap=True,
                                          patience="once", retry_waits=[0, 0]))
    return result, seen


@pytest.mark.usefixtures("helium")
def test_helium_busy_retries_then_uses_the_strong_backup(monkeypatch):
    helium, backup = gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP
    busy = [LLMError("busy", "unavailable")] * 3
    result, seen = _complete_gemini_with_outcomes(monkeypatch, {helium: busy, backup: [None]})
    assert seen == [helium, helium, helium, backup]
    assert result.model == backup and not result.fallback_used


@pytest.mark.usefixtures("helium")
def test_helium_timeout_goes_straight_to_the_light_fallback(monkeypatch):
    helium, backup = gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP
    cheap = gateway.load_models()["gemini"]["cheap"]
    result, seen = _complete_gemini_with_outcomes(
        monkeypatch, {helium: [LLMError("timeout", "timeout")], backup: [], cheap: [None]})
    assert seen == [helium, cheap] and result.model == cheap and result.fallback_used


@pytest.mark.usefixtures("helium")
def test_helium_rate_limit_retries_then_uses_the_strong_backup(monkeypatch):
    helium, backup = gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP
    busy = [LLMError("busy", "rate_limit")] * 3
    result, seen = _complete_gemini_with_outcomes(monkeypatch, {helium: busy, backup: [None]})
    assert seen == [helium, helium, helium, backup]
    assert result.model == backup and not result.fallback_used


@pytest.mark.usefixtures("helium")
def test_unusual_backup_error_keeps_the_light_fallback(monkeypatch):
    helium, backup = gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP
    cheap = gateway.load_models()["gemini"]["cheap"]
    busy = [LLMError("busy", "unavailable")] * 3
    result, seen = _complete_gemini_with_outcomes(
        monkeypatch, {helium: busy, backup: [LLMError("wrong key", "auth")], cheap: [None]})
    assert seen == [helium, helium, helium, backup, cheap]
    assert result.model == cheap and result.fallback_used


@pytest.mark.usefixtures("helium")
def test_both_strong_models_busy_then_use_the_existing_light_fallback(monkeypatch):
    helium, backup = gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP
    cheap = gateway.load_models()["gemini"]["cheap"]
    busy = [LLMError("busy", "unavailable")] * 3
    result, seen = _complete_gemini_with_outcomes(monkeypatch, {helium: busy, backup: [LLMError("busy", "unavailable")], cheap: [None]})
    assert seen == [helium, helium, helium, backup, cheap]
    assert result.model == cheap and result.fallback_used


@pytest.mark.usefixtures("helium")
def test_helium_daily_limit_uses_the_backup_before_the_light_model(monkeypatch):
    helium, backup = gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP
    result, seen = _complete_gemini_with_outcomes(
        monkeypatch, {helium: [LLMError("daily", "quota_exhausted")], backup: [None]})
    assert seen == [helium, backup] and result.model == backup and not result.fallback_used


@pytest.mark.usefixtures("helium")
def test_daily_limits_on_both_strong_models_use_the_existing_light_fallback(monkeypatch):
    helium, backup = gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP
    cheap = gateway.load_models()["gemini"]["cheap"]
    exhausted = LLMError("daily", "quota_exhausted")
    result, seen = _complete_gemini_with_outcomes(monkeypatch, {helium: [exhausted], backup: [exhausted], cheap: [None]})
    assert seen == [helium, backup, cheap] and result.model == cheap and result.fallback_used


def test_wrong_key_does_not_try_the_strong_backup(monkeypatch, helium):
    seen = []

    async def request(**call):
        seen.append(call["model"])
        raise LLMError("wrong key", "auth")

    monkeypatch.setattr(gateway, "_request", request)
    with pytest.raises(LLMError) as info:
        asyncio.run(gateway.complete(provider="gemini", api_key="k", messages=[], tier="strong", fallback_to_cheap=True,
                                     patience="once", retry_waits=[0, 0]))
    assert info.value.kind == "auth" and seen == [gateway.GEMINI_HELIUM]


def test_a_saved_gemini_3_6_flash_choice_does_not_try_the_backup(monkeypatch):
    seen = []
    old, cheap = gateway.GEMINI_HELIUM_BACKUP, gateway.load_models()["gemini"]["cheap"]

    async def request(**call):
        seen.append(call["model"])
        if call["model"] == old:
            raise LLMError("busy", "unavailable")
        return gateway.LLMResult(text="ok", model=call["model"], tokens_in=1, tokens_out=1, seconds=0.1)

    monkeypatch.setattr(gateway, "_request", request)
    token = gateway.llm_overrides.set(gateway.LLMOverrides(strong_model=old))
    try:
        result = asyncio.run(gateway.complete(provider="gemini", api_key="k", messages=[], tier="strong", fallback_to_cheap=True,
                                              patience="once", retry_waits=[]))
    finally:
        gateway.llm_overrides.reset(token)
    assert seen == [old, cheap] and result.model == cheap and result.fallback_used
