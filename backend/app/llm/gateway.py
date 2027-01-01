"""Routes LLM calls through configured models, retries, and fallbacks."""
import asyncio
import logging
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import httpx
import litellm
import yaml

from app.settings import new_planner_on

Tier = Literal["cheap", "strong"]
Thinking = Literal["low", "medium", "high"]
Patience = Literal["interactive", "background", "once", "strong_step"]

MODELS_FILE = Path(__file__).resolve().parents[2] / "config" / "models.yaml"

TIMEOUTS: dict[str, float] = {"cheap": 30.0, "strong": 150.0}
RETRY_KINDS = {"unavailable", "rate_limit", "connection"}
FALLBACK_KINDS = {"unavailable", "timeout", "quota_exhausted"}
BACKUP_KINDS = {"unavailable", "rate_limit", "quota_exhausted"}
BACKOFF_SECONDS: dict[str, list[float]] = {
    "interactive": [2, 5],
    "background": [5, 15, 30, 60],
    "once": [],
    "strong_step": [5, 15, 30],
}

HARD_LIMIT_MARGIN = 5.0
GEMINI_HELIUM = "gemini/gemini-helium"
GEMINI_HELIUM_BACKUP = "gemini/gemini-3.6-flash"
GEMINI_HELIUM_OUTPUT_LIMIT = 65_536

log = logging.getLogger("studygraph.llm")

litellm.drop_params = True
litellm.suppress_debug_info = True


# Match provider retry delays in rate-limit text.
_RETRY_HINT = re.compile(r'retryDelay"?\s*:\s*"?(\d+(?:\.\d+)?)s|retry in (\d+(?:\.\d+)?)\s*s', re.IGNORECASE)


def retry_hint_seconds(error_text: str) -> float | None:
    """Return the provider's retry delay in seconds, if present."""
    match = _RETRY_HINT.search(error_text)
    if not match:
        return None
    return float(match.group(1) or match.group(2))


def describe_wait(seconds: float) -> str:
    """Format a retry delay for display."""
    if seconds >= 3600:
        return f"about {round(seconds / 3600)} h"
    if seconds >= 120:
        return f"about {round(seconds / 60)} min"
    return f"about {round(seconds)} s"


def http_status(error: BaseException) -> int | None:
    """Return the status from an underlying provider response, if present."""
    seen: set[int] = set()
    todo: list[BaseException | None] = [error]
    while todo:
        current = todo.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, httpx.HTTPStatusError):
            return current.response.status_code
        todo += [current.__cause__, current.__context__, getattr(current, "original_exception", None)]
    return None


class LLMError(Exception):
    def __init__(self, message: str, kind: str = "other", retry_after: float | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after
        self.status = status


@dataclass
class CallRecord:
    """Metadata for one provider request; excludes request content and credentials."""

    model: str
    ok: bool
    seconds: float
    finish_reason: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    reasoning_tokens: int = 0
    error_kind: str | None = None
    fallback: bool = False
    status: int | None = None

    def describe(self) -> str:
        if self.ok:
            return (f"{self.model} | ok | finish={self.finish_reason} | in={self.tokens_in} out={self.tokens_out} "
                    f"(thinking={self.reasoning_tokens}) | {self.seconds}s{' | fallback' if self.fallback else ''}")
        status = f" status={self.status}" if self.status else ""
        return f"{self.model} | FAILED kind={self.error_kind}{status} | {self.seconds}s{' | fallback' if self.fallback else ''}"


@dataclass(frozen=True)
class LLMOverrides:
    """Per-request model and thinking overrides."""

    cheap_model: str | None = None
    strong_model: str | None = None
    thinking: Thinking | None = None


llm_overrides: ContextVar[LLMOverrides | None] = ContextVar("llm_overrides", default=None)
call_recorder: ContextVar[list[CallRecord] | None] = ContextVar("call_recorder", default=None)
call_label: ContextVar[str] = ContextVar("call_label", default="")


def _record(record: CallRecord) -> None:
    log.info("%scall: %s", f"job {call_label.get()} " if call_label.get() else "", record.describe())
    recorder = call_recorder.get()
    if recorder is not None:
        recorder.append(record)


class RetrySlot:
    """Releases a concurrency slot while a request waits to retry."""

    def __init__(self, gate: asyncio.Semaphore) -> None:
        self.gate, self.held = gate, False

    async def __aenter__(self) -> "RetrySlot":
        await self._take()
        self._token = retry_slot.set(self)
        return self

    async def __aexit__(self, *_exc) -> None:
        retry_slot.reset(self._token)
        self._give_back()

    async def sleep(self, seconds: float) -> None:
        self._give_back()
        await asyncio.sleep(seconds)
        await self._take()

    async def _take(self) -> None:
        await self.gate.acquire()
        self.held = True

    def _give_back(self) -> None:
        if self.held:                 # Cancellation while waiting leaves the slot released.
            self.held = False
            self.gate.release()


retry_slot: ContextVar[RetrySlot | None] = ContextVar("retry_slot", default=None)


@dataclass
class LLMResult:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    seconds: float
    fallback_used: bool = False
    finish_reason: str | None = None
    reasoning_tokens: int = 0

    def describe(self) -> str:
        """Return a content-free usage summary for logs."""
        return (f"{self.model} | finish={self.finish_reason} | in={self.tokens_in} "
                f"out={self.tokens_out} (thinking={self.reasoning_tokens}) | {self.seconds}s")


@lru_cache
def load_models() -> dict[str, dict[str, str]]:
    """Load the provider model configuration."""
    with MODELS_FILE.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def resolve_model(provider: str, tier: Tier, override: str | None = None) -> str:
    """Choose a model override or the configured model for the tier."""
    if override:
        return override
    chosen = llm_overrides.get()
    if chosen is not None and (chosen.cheap_model if tier == "cheap" else chosen.strong_model):
        return (chosen.cheap_model if tier == "cheap" else chosen.strong_model)  # type: ignore[return-value]
    return default_model(provider, tier)


def default_model(provider: str, tier: Tier) -> str:
    """Return the configured default. The area-by-area planner may name its own strong model."""
    models = load_models()
    if provider not in models:
        raise LLMError(f"Provider '{provider}' is not configured yet.", "not_found")
    if tier == "strong" and new_planner_on():
        return models[provider].get("strong_new_planner", models[provider]["strong"])
    return models[provider][tier]


def same_model(provider: str) -> bool:
    return resolve_model(provider, "strong") == resolve_model(provider, "cheap")


def _configured_tier(provider: str, key: str) -> Tier:
    value = load_models().get(provider, {}).get(key, "strong")
    return value if value in ("cheap", "strong") else "strong"  # type: ignore[return-value]


def details_tier_for(provider: str) -> Tier:
    return _configured_tier(provider, "details_tier")


def planner_tier_for(provider: str) -> Tier:
    return _configured_tier(provider, "planner_tier")


def educator_tier_for(provider: str) -> Tier:
    return _configured_tier(provider, "educator_tier")


def reviewer_tier_for(provider: str) -> Tier:
    return _configured_tier(provider, "reviewer_tier")


async def _call_once(*, fallback: bool = False, **request) -> LLMResult:
    start = time.perf_counter()
    try:
        result = await _request(**request)
    except LLMError as err:
        _record(CallRecord(model=request["model"], ok=False, seconds=round(time.perf_counter() - start, 1),
                           error_kind=err.kind, status=err.status, fallback=fallback))
        raise
    _record(CallRecord(model=result.model, ok=True, seconds=result.seconds, finish_reason=result.finish_reason,
                       tokens_in=result.tokens_in, tokens_out=result.tokens_out,
                       reasoning_tokens=result.reasoning_tokens, fallback=fallback))
    return result


async def _request(
    *, model: str, api_key: str, messages: list[dict[str, str]], json_mode: bool,
    temperature: float | None, thinking: Thinking | None, max_tokens: int, timeout: float,
) -> LLMResult:
    kwargs = {
        "model": model,
        "messages": messages,
        "api_key": api_key,
        "max_tokens": max_tokens,
        "timeout": timeout,
        "num_retries": 0,        # Retries are handled in this module.
    }
    if temperature is not None and model != GEMINI_HELIUM:
        kwargs["temperature"] = temperature
    if thinking is not None:
        kwargs["reasoning_effort"] = thinking
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    start = time.perf_counter()
    # Suppress provider errors that may include request details.
    # Catch timeouts before connection errors because they subclass them.
    try:
        # LiteLLM timeouts are per phase, so cap total request time too.
        response = await asyncio.wait_for(litellm.acompletion(**kwargs), timeout + HARD_LIMIT_MARGIN)
    except asyncio.TimeoutError:
        raise LLMError(f"The model did not answer within {timeout:.0f}s.", "timeout") from None
    except litellm.AuthenticationError as exc:
        raise LLMError("The provider rejected this API key.", "auth", status=http_status(exc)) from None
    except litellm.NotFoundError as exc:
        raise LLMError(f"Model '{model}' was not found for this provider.", "not_found", status=http_status(exc)) from None
    except litellm.RateLimitError as exc:
        # Extract the hint before suppressing the provider error.
        raise LLMError(
            "The provider's rate limit was reached. Try again shortly.", "rate_limit",
            retry_after=retry_hint_seconds(str(exc)), status=http_status(exc),
        ) from None
    except litellm.Timeout as exc:
        raise LLMError(f"The model did not answer within {timeout:.0f}s.", "timeout", status=http_status(exc)) from None
    except (litellm.ServiceUnavailableError, litellm.InternalServerError) as exc:
        raise LLMError("The provider is overloaded right now. Try again shortly.", "unavailable", status=http_status(exc)) from None
    except litellm.APIConnectionError as exc:
        raise LLMError("Could not reach the provider.", "connection", status=http_status(exc)) from None
    except Exception as exc:
        raise LLMError(f"LLM call failed ({type(exc).__name__}).", status=http_status(exc)) from None

    usage = getattr(response, "usage", None)
    details = getattr(usage, "completion_tokens_details", None)
    return LLMResult(
        text=response.choices[0].message.content or "",
        finish_reason=getattr(response.choices[0], "finish_reason", None),
        reasoning_tokens=getattr(details, "reasoning_tokens", 0) or 0,
        model=model,
        tokens_in=getattr(usage, "prompt_tokens", 0) or 0,
        tokens_out=getattr(usage, "completion_tokens", 0) or 0,
        seconds=round(time.perf_counter() - start, 1),
    )


async def _call_with_retries(*, patience: Patience, fallback: bool = False, waits: list[float] | None = None, **call) -> LLMResult:
    """Retry eligible failures, consuming the supplied wait list."""
    waits = list(BACKOFF_SECONDS[patience]) if waits is None else waits
    longest = max(waits, default=0)
    while True:
        try:
            return await _call_once(fallback=fallback, **call)
        except LLMError as err:
            if err.kind == "rate_limit" and err.retry_after is not None and err.retry_after > longest:
                # A longer provider limit outlasts every configured retry wait.
                if err.retry_after >= 3600:
                    message = f"The provider's daily quota is used up; it resets in {describe_wait(err.retry_after)}."
                else:
                    message = f"The provider's rate limit is active; it clears in {describe_wait(err.retry_after)}."
                raise LLMError(message, "quota_exhausted", retry_after=err.retry_after) from None
            if err.kind not in RETRY_KINDS or not waits:
                raise
            slot = retry_slot.get()
            wait = waits.pop(0)
            await (slot.sleep(wait) if slot else asyncio.sleep(wait))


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
    patience: Patience = "interactive",
    retry_waits: list[float] | None = None,
) -> LLMResult:
    """Send one chat request and return response and usage details."""
    chosen = llm_overrides.get()
    if chosen is not None and chosen.thinking is not None and thinking is not None:
        thinking = chosen.thinking             # Overrides adjust requested thinking without enabling it.
    original_thinking = thinking
    model = resolve_model(provider, tier, model_override)
    original_max_tokens = max_tokens
    if model == GEMINI_HELIUM:
        thinking = thinking or "medium"
        max_tokens = min(max_tokens + 8000, GEMINI_HELIUM_OUTPUT_LIMIT)
    call = {
        "api_key": api_key,
        "messages": messages,
        "json_mode": json_mode,
        "temperature": temperature,
        "thinking": thinking,
        "max_tokens": max_tokens,
        "patience": patience,
    }
    try:
        return await _call_with_retries(model=model, timeout=timeout or TIMEOUTS[tier], waits=retry_waits, **call)
    except LLMError as err:
        tried = {model}
        if tier == "strong" and model == GEMINI_HELIUM and err.kind in BACKUP_KINDS:
            tried.add(GEMINI_HELIUM_BACKUP)
            try:
                return await _call_with_retries(model=GEMINI_HELIUM_BACKUP, timeout=timeout or TIMEOUTS["strong"], waits=[],
                                                **(call | {"max_tokens": original_max_tokens, "thinking": original_thinking}))
            except LLMError as backup_err:
                if backup_err.kind in FALLBACK_KINDS:
                    err = backup_err
        if not (fallback_to_cheap and tier == "strong" and err.kind in FALLBACK_KINDS):
            raise err

        cheap_model = resolve_model(provider, "cheap")
        if cheap_model in tried:
            raise err

    # Preserve the caller's timeout when falling back.
    result = await _call_with_retries(model=cheap_model, timeout=timeout or TIMEOUTS["cheap"], fallback=True,
                                      **(call | {"max_tokens": original_max_tokens, "thinking": original_thinking}))
    result.fallback_used = True
    return result
