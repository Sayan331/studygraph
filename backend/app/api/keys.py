"""
keys.py - the /keys/test endpoint.

Why this file exists:
- Lets a user check that their LLM key works before starting a long job.
- Proves the whole chain: request header -> gateway -> LiteLLM -> provider -> reply.
The key arrives in the X-LLM-Key header, is used for one tiny call, and is never stored or logged.
No fallback here: a key test must report what really happened.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from app.api.deps import invited_user_id
from app.llm.gateway import LLMError, Tier, complete
from app.api.throttle import rate_limit

router = APIRouter(prefix="/keys", tags=["keys"])


class KeyTestResult(BaseModel):
    ok: bool
    provider: str
    model: str
    reply: str
    tokens_in: int
    tokens_out: int
    seconds: float


@router.post("/test", response_model=KeyTestResult, dependencies=[Depends(rate_limit("job"))])
async def test_key(
    x_llm_key: Annotated[str, Header(alias="X-LLM-Key", min_length=1)],
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    tier: Tier = "cheap",
    _user_id: str = Depends(invited_user_id),            # sign-in required: strangers must not use our server as a free LLM proxy
) -> KeyTestResult:
    """Make one tiny LLM call with the user's key and report whether it worked."""
    provider = x_llm_provider.strip().lower()
    try:
        result = await complete(
            provider=provider,
            api_key=x_llm_key,
            tier=tier,
            messages=[{"role": "user", "content": "Reply with exactly: StudyGraph key OK"}],
            max_tokens=256,
        )
    except LLMError as exc:
        # 400 = "your request had a problem" (bad key, unknown provider...), with a safe message.
        raise HTTPException(status_code=400, detail=str(exc)) from None

    return KeyTestResult(
        ok=True,
        provider=provider,
        model=result.model,
        reply=result.text.strip(),
        tokens_in=result.tokens_in,
        tokens_out=result.tokens_out,
        seconds=result.seconds,
    )