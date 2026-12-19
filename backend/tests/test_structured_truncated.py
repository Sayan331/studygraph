"""
test_structured_truncated.py - a reply cut off at max_tokens must not trigger the repair call.

Why: on 19 Dec the strong model spent 3,497 of its 6,000 output tokens on hidden thinking, so the
JSON was cut mid-string. Sending that stump back for "repair" wastes a slow request and hits the
same limit. No network: `complete` is replaced by a fake.
"""
import asyncio

import pytest
from pydantic import BaseModel

from app.llm import structured
from app.llm.gateway import LLMError, LLMResult


class Tiny(BaseModel):
    name: str


def _run(monkeypatch, replies):
    calls = []

    async def fake_complete(**kw):
        calls.append(kw)
        return replies.pop(0)

    monkeypatch.setattr(structured, "complete", fake_complete)
    run = lambda: asyncio.run(structured.generate_structured(  # noqa: E731
        Tiny, provider="gemini", api_key="k", system="s", user="u", max_tokens=100))
    return calls, run


def _result(text, finish):
    return LLMResult(text=text, model="m", tokens_in=1, tokens_out=100, seconds=0.1,
                     finish_reason=finish, reasoning_tokens=60)


def test_truncated_reply_raises_without_repair_call(monkeypatch):
    calls, run = _run(monkeypatch, [_result('{"name": "unterminat', "length")])
    with pytest.raises(LLMError) as info:
        run()
    assert info.value.kind == "truncated"
    assert len(calls) == 1                      # no repair call was spent
    assert "60 of 100" in str(info.value)       # says how much was hidden thinking


def test_broken_json_that_finished_normally_still_gets_one_repair(monkeypatch):
    calls, run = _run(monkeypatch, [_result("not json", "stop"), _result('{"name": "ok"}', "stop")])
    assert run().value.name == "ok"
    assert len(calls) == 2
