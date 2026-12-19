"""
test_gateway_hard_timeout.py - the gateway must enforce a wall-clock limit itself.

Why: LiteLLM's `timeout` is per phase (connect/read), not for the whole request. `_call_once`
also wraps the request in asyncio.wait_for. No network: `litellm.acompletion` is replaced by a fake
that never finishes, and the margin is set to 0 so the test takes a fraction of a second.
"""
import asyncio

import pytest

from app.llm import gateway
from app.llm.gateway import LLMError


def test_request_that_never_finishes_becomes_a_timeout(monkeypatch):
    async def never_answers(**_kw):
        await asyncio.sleep(30)

    monkeypatch.setattr(gateway.litellm, "acompletion", never_answers)
    monkeypatch.setattr(gateway, "HARD_LIMIT_MARGIN", 0.0)
    call = dict(model="m", api_key="k", messages=[], json_mode=False, temperature=None,
                thinking=None, max_tokens=10, timeout=0.05)
    with pytest.raises(LLMError) as info:
        asyncio.run(gateway._call_once(**call))
    assert info.value.kind == "timeout"
    assert "0s" in str(info.value) or "answer within" in str(info.value)
