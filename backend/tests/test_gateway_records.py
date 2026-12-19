"""
test_gateway_records.py - every provider request is logged and recorded, even when it fails.

Why: on 19 Dec a failed job lost its per-call details (model, tokens, finish reason, error kind) because the
calls only came back inside a result that never arrived. Now the gateway records each request as it ends.
No network: `litellm.acompletion` is replaced by a fake.
"""
import asyncio
import logging
from types import SimpleNamespace

import pytest

from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError

REQUEST = dict(model="gemini/x", api_key="SECRET-KEY", messages=[], json_mode=False, temperature=None,
               thinking=None, max_tokens=10, timeout=5)


def _response(finish="stop"):
    usage = SimpleNamespace(prompt_tokens=7, completion_tokens=20, completion_tokens_details=SimpleNamespace(reasoning_tokens=5))
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="hi"), finish_reason=finish)], usage=usage)


@pytest.fixture
def recorder():
    records: list[CallRecord] = []
    token = gateway.call_recorder.set(records)
    label = gateway.call_label.set("abc12345")
    yield records
    gateway.call_recorder.reset(token)
    gateway.call_label.reset(label)


def test_successful_request_is_recorded_and_logged_without_secrets(monkeypatch, recorder, caplog):
    async def fake(**_kw):
        return _response("length")
    monkeypatch.setattr(gateway.litellm, "acompletion", fake)
    with caplog.at_level(logging.INFO, logger="studygraph.llm"):
        asyncio.run(gateway._call_once(**REQUEST))
    r = recorder[0]
    assert (r.model, r.ok, r.finish_reason, r.tokens_in, r.tokens_out, r.reasoning_tokens) == ("gemini/x", True, "length", 7, 20, 5)
    text = caplog.text
    assert "job abc12345 call: gemini/x | ok | finish=length | in=7 out=20 (thinking=5)" in text
    assert "SECRET-KEY" not in text


def test_failed_request_is_recorded_with_its_error_kind(monkeypatch, recorder, caplog):
    async def never(**_kw):
        await asyncio.sleep(30)
    monkeypatch.setattr(gateway.litellm, "acompletion", never)
    monkeypatch.setattr(gateway, "HARD_LIMIT_MARGIN", 0.0)
    with caplog.at_level(logging.INFO, logger="studygraph.llm"), pytest.raises(LLMError):
        asyncio.run(gateway._call_once(**{**REQUEST, "timeout": 0.05}))
    assert [(r.ok, r.error_kind) for r in recorder] == [(False, "timeout")]
    assert "FAILED kind=timeout" in caplog.text


def test_every_retry_attempt_is_a_record_and_fallback_is_marked(monkeypatch, recorder):
    attempts = {"n": 0}

    async def flaky(**_kw):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise gateway.litellm.ServiceUnavailableError("overloaded", "gemini", "x")
        return _response()

    async def no_sleep(_s):
        pass

    monkeypatch.setattr(gateway.litellm, "acompletion", flaky)
    monkeypatch.setattr(gateway.asyncio, "sleep", no_sleep)
    asyncio.run(gateway._call_with_retries(patience="background", fallback=True, **REQUEST))
    assert [(r.ok, r.error_kind, r.fallback) for r in recorder] == [(False, "unavailable", True), (False, "unavailable", True), (True, None, True)]


def test_without_a_recorder_nothing_breaks(monkeypatch):
    async def fake(**_kw):
        return _response()
    monkeypatch.setattr(gateway.litellm, "acompletion", fake)
    assert asyncio.run(gateway._call_once(**REQUEST)).text == "hi"
