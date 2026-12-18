"""
gateway.py - the single door through which every LLM call passes.

Why this file exists:
- Agents ask for a provider + tier ("cheap"/"strong"); this file picks the model from
  config/models.yaml and calls it through LiteLLM, which speaks every provider's format.
- Timeouts, retries and an optional strong->cheap fallback live in one place.
- Errors become safe messages (never containing the user's key) with a `kind` code can act on.
- Each result reports tokens and seconds, for usage limits and evaluation.
- `thinking` ("low"/"medium"/"high") maps to LiteLLM's reasoning_effort, which each provider
  translates into its own thinking control; models that can't think simply ignore it.
The user's key is passed in per call and never stored.

Lessons from bug built in here:
- Free-tier "strong" models can queue for ~60s or return 503, so strong gets a longer timeout.
- Timeouts are never retried (retrying multiplies the user's wait); only overloads,
  rate limits and dropped connections are, with short back-off.
- temperature is sent only when asked for: it is deprecated for Gemini 3+ models.
"""
import asyncio
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import litellm
import yaml

Tier = Literal["cheap", "strong"]
Thinking = Literal["low", "medium", "high"]

# backend/app/llm/gateway.py -> parents[2] is backend/
MODELS_FILE = Path(__file__).resolve().parents[2] / "config" / "models.yaml"

TIMEOUTS: dict[str, float] = {"cheap": 30.0, "strong": 150.0}  # seconds per attempt; free-tier strong took up to 108s
RETRY_KINDS = {"unavailable", "rate_limit", "connection"}       # worth trying again
BACKOFF_SECONDS = [2, 5]                                        # waits before retry 1 and 2

litellm.drop_params = True           # silently skip options a provider or model doesn't support
litellm.suppress_debug_info = True   # keep LiteLLM's extra hints out of our logs


class LLMError(Exception):
    """Any LLM failure, with a user-safe message and a `kind` code."""

    def __init__(self, message: str, kind: str = "other") -> None:
        super().__init__(message)
        self.kind = kind  # auth, not_found, rate_limit, timeout, unavailable, connection, bad_output, other


@dataclass
class LLMResult:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    seconds: float
    fallback_used: bool = False


@lru_cache
def load_models() -> dict[str, dict[str, str]]:
    """Read models.yaml once and keep it in memory."""
    with MODELS_FILE.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def resolve_model(provider: str, tier: Tier, override: str | None = None) -> str:
    """Pick the model: a user's override wins, otherwise the provider's tier from models.yaml."""
    if override:
        return override
    models = load_models()
    if provider not in models:
        raise LLMError(f"Provider '{provider}' is not configured yet.", "not_found")
    return models[provider][tier]


async def _call_once(
    *, model: str, api_key: str, messages: list[dict[str, str]], json_mode: bool,
    temperature: float | None, thinking: Thinking | None, max_tokens: int, timeout: float,
) -> LLMResult:
    """Exactly one request to the provider; failures become LLMError with a kind."""
    kwargs = {
        "model": model,
        "messages": messages,
        "api_key": api_key,      # the user's key, used for this call only
        "max_tokens": max_tokens,
        "timeout": timeout,
        "num_retries": 0,        # we do our own, smarter retries below
    }
    if temperature is not None:
        kwargs["temperature"] = temperature
    if thinking is not None:
        kwargs["reasoning_effort"] = thinking
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    start = time.perf_counter()
    # `from None` drops the library's original error, which might echo request details.
    # Order matters: Timeout is a kind of connection error, so it is caught first.
    try:
        response = await litellm.acompletion(**kwargs)
    except litellm.AuthenticationError:
        raise LLMError("The provider rejected this API key.", "auth") from None
    except litellm.NotFoundError:
        raise LLMError(f"Model '{model}' was not found for this provider.", "not_found") from None
    except litellm.RateLimitError:
        raise LLMError("The provider's rate limit was reached. Try again shortly.", "rate_limit") from None
    except litellm.Timeout:
        raise LLMError(f"The model did not answer within {timeout:.0f}s.", "timeout") from None
    except (litellm.ServiceUnavailableError, litellm.InternalServerError):
        raise LLMError("The provider is overloaded right now. Try again shortly.", "unavailable") from None
    except litellm.APIConnectionError:
        raise LLMError("Could not reach the provider.", "connection") from None
    except Exception as exc:
        raise LLMError(f"LLM call failed ({type(exc).__name__}).") from None

    usage = getattr(response, "usage", None)
    return LLMResult(
        text=response.choices[0].message.content or "",
        model=model,
        tokens_in=getattr(usage, "prompt_tokens", 0) or 0,
        tokens_out=getattr(usage, "completion_tokens", 0) or 0,
        seconds=round(time.perf_counter() - start, 1),
    )


async def _call_with_retries(**call) -> LLMResult:
    """Retry only failures that retrying can fix, waiting a little longer each time."""
    for attempt in range(len(BACKOFF_SECONDS) + 1):
        try:
            return await _call_once(**call)
        except LLMError as err:
            if err.kind not in RETRY_KINDS or attempt == len(BACKOFF_SECONDS):
                raise
            await asyncio.sleep(BACKOFF_SECONDS[attempt])
    raise LLMError("LLM call failed after retries.")  # not reached; keeps type checkers happy


async def complete(
    *,
    provider: str,
    api_key: str,
    messages: list[dict[str, str]],
    tier: Tier = "cheap",
    model_override: str | None = None,
    json_mode: bool = False,
    temperature: float | None = None,
    thinking: Thinking | None = None,
    max_tokens: int = 2048,
    timeout: float | None = None,
    fallback_to_cheap: bool = False,
) -> LLMResult:
    """Send one chat request and return the reply text, token counts and time taken.

    thinking: None = the model's default; otherwise how hard the model should reason first.
    fallback_to_cheap: if the strong model is overloaded or times out, answer with the
    cheap model instead and mark the result fallback_used=True. Off by default.
    """
    call = {
        "api_key": api_key,
        "messages": messages,
        "json_mode": json_mode,
        "temperature": temperature,
        "thinking": thinking,
        "max_tokens": max_tokens,
    }
    model = resolve_model(provider, tier, model_override)
    try:
        return await _call_with_retries(model=model, timeout=timeout or TIMEOUTS[tier], **call)
    except LLMError as err:
        if not (fallback_to_cheap and tier == "strong" and err.kind in {"unavailable", "timeout"}):
            raise

    cheap_model = resolve_model(provider, "cheap")
    # Keep the caller's timeout: a big job (like a whole concept graph) needs it on any model.
    result = await _call_with_retries(model=cheap_model, timeout=timeout or TIMEOUTS["cheap"], **call)
    result.fallback_used = True
    return result