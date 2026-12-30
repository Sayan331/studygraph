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

Lessons built in here:
- Free-tier "strong" models can queue for ~60s or return 503, so strong gets a longer
  timeout; timeouts are never retried (retrying multiplies the wait); only overloads, rate
  limits and dropped connections are; temperature is sent only when asked for.
- Overload spikes often outlast a few seconds. `patience` sets how long to keep
  retrying: "interactive" (a user is waiting) or "background" (a job can wait ~2 minutes).
- LiteLLM's timeout is per phase, not total, so `_call_once` also wraps the request in
  asyncio.wait_for (timeout + 5 s) as a hard wall-clock limit; a reply cut off at max_tokens is
  reported through LLMResult.finish_reason (structured.py raises kind="truncated").
- Every provider request (each retry too, success or failure) is logged and, when a caller has
  set `call_recorder`, appended to its list as a `CallRecord`. A failed job can then still report model,
  tokens, finish reason, seconds, error kind and HTTP status for every request it made.
- The HTTP status is read from the provider's real reply (`http_status`), not from LiteLLM's exception: LiteLLM
  fills in a number of its own when nothing came back (408) and renames some replies (529 becomes 500).
- A 429 can mean "wait a few seconds" or "daily quota used up, back in 11 hours". The
  provider says which in its retry hint; if the hint is longer than our longest back-off we stop
  at once with kind="quota_exhausted" instead of burning requests, and the cheap-model fallback
  (which has its own quota) may still answer.
"""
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

Tier = Literal["cheap", "strong"]
Thinking = Literal["low", "medium", "high"]
Patience = Literal["interactive", "background", "once", "strong_step"]

# backend/app/llm/gateway.py -> parents[2] is backend/
MODELS_FILE = Path(__file__).resolve().parents[2] / "config" / "models.yaml"

TIMEOUTS: dict[str, float] = {"cheap": 30.0, "strong": 150.0}  # seconds per attempt; free-tier strong took up to 108s
RETRY_KINDS = {"unavailable", "rate_limit", "connection"}       # worth trying again
FALLBACK_KINDS = {"unavailable", "timeout", "quota_exhausted"}  # strong -> cheap may still answer
BACKUP_KINDS = {"unavailable", "rate_limit", "quota_exhausted"}
BACKOFF_SECONDS: dict[str, list[float]] = {                     # waits before each retry
    "interactive": [2, 5],           # a person is waiting: give up after ~7 s of waiting
    "background": [5, 15, 30, 60],   # a job can ride out spikes of up to ~2 minutes
    "once": [],                      # a single quick try: the caller has another model to fall back to
    "strong_step": [5, 15, 30],      # a scarce strong-model answer with a lighter model behind it: 3 tries after a busy reply
}

HARD_LIMIT_MARGIN = 5.0  # seconds added to `timeout` for the wall-clock cap in _call_once
GEMINI_HELIUM = "gemini/gemini-helium"
GEMINI_HELIUM_BACKUP = "gemini/gemini-3.6-flash"
GEMINI_HELIUM_OUTPUT_LIMIT = 65_536

log = logging.getLogger("studygraph.llm")

litellm.drop_params = True           # silently skip options a provider or model doesn't support
litellm.suppress_debug_info = True   # keep LiteLLM's extra hints out of our logs


# The provider's own "come back in N seconds" hint, as found in a 429 error text
# (Gemini: `"retryDelay": "41403s"` or "Please retry in 4.2s"). We read only the number.
_RETRY_HINT = re.compile(r'retryDelay"?\s*:\s*"?(\d+(?:\.\d+)?)s|retry in (\d+(?:\.\d+)?)\s*s', re.IGNORECASE)


def retry_hint_seconds(error_text: str) -> float | None:
    """Seconds the provider asks us to wait, or None if the error text has no hint."""
    match = _RETRY_HINT.search(error_text)
    if not match:
        return None
    return float(match.group(1) or match.group(2))


def describe_wait(seconds: float) -> str:
    """Human wording for a wait: 'about 11 h', 'about 5 min', 'about 30 s'."""
    if seconds >= 3600:
        return f"about {round(seconds / 3600)} h"
    if seconds >= 120:
        return f"about {round(seconds / 60)} min"
    return f"about {round(seconds)} s"


def http_status(error: BaseException) -> int | None:
    """The HTTP status the provider really sent, found on the underlying httpx error. None if it sent no reply
    (our own timeout, no connection). Only the number is read, never the reply's text."""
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
    """Any LLM failure, with a user-safe message and a `kind` code."""

    def __init__(self, message: str, kind: str = "other", retry_after: float | None = None, status: int | None = None) -> None:
        super().__init__(message)
        # auth, not_found, rate_limit, quota_exhausted, timeout, unavailable, connection,
        # bad_output, truncated (raised by structured.py), other
        self.kind = kind
        self.retry_after = retry_after  # seconds the provider asked us to wait, if it said
        self.status = status            # HTTP status of the provider's reply, if there was one


@dataclass
class CallRecord:
    """One request to a provider, successful or not. Never holds text, keys or prompts."""

    model: str
    ok: bool
    seconds: float
    finish_reason: str | None = None   # "stop" = finished; "length" = cut off at max_tokens
    tokens_in: int = 0
    tokens_out: int = 0
    reasoning_tokens: int = 0
    error_kind: str | None = None      # timeout, unavailable, rate_limit, quota_exhausted, auth...
    fallback: bool = False             # True = the cheap model answering after the strong one failed
    status: int | None = None          # HTTP status of a failed request; None when the provider sent no reply

    def describe(self) -> str:
        if self.ok:
            return (f"{self.model} | ok | finish={self.finish_reason} | in={self.tokens_in} out={self.tokens_out} "
                    f"(thinking={self.reasoning_tokens}) | {self.seconds}s{' | fallback' if self.fallback else ''}")
        status = f" status={self.status}" if self.status else ""
        return f"{self.model} | FAILED kind={self.error_kind}{status} | {self.seconds}s{' | fallback' if self.fallback else ''}"


# A job sets this to a fresh list; every request made inside it (including in tasks it starts) adds a record.
@dataclass(frozen=True)
class LLMOverrides:
    """The learner's per-request choices (settings page, validated against models.yaml `allowed` by app/api/models.py).

    cheap_model / strong_model replace the models.yaml model of that tier; thinking replaces the level of every call whose agent asked for
    thinking (it never switches thinking on for a call that wanted none). None = keep the default.
    """

    cheap_model: str | None = None
    strong_model: str | None = None
    thinking: Thinking | None = None


llm_overrides: ContextVar[LLMOverrides | None] = ContextVar("llm_overrides", default=None)
call_recorder: ContextVar[list[CallRecord] | None] = ContextVar("call_recorder", default=None)
# Label put in front of the log line of each request (the runner sets the job id).
call_label: ContextVar[str] = ContextVar("call_label", default="")


def _record(record: CallRecord) -> None:
    log.info("%scall: %s", f"job {call_label.get()} " if call_label.get() else "", record.describe())
    recorder = call_recorder.get()
    if recorder is not None:
        recorder.append(record)


class RetrySlot:
    """One place in a limit on calls running at once (`gate`) that is handed back while a retry is only waiting.

    Without it, two modules waiting out an overload hold both places and nothing else starts. Inside `async with RetrySlot(gate):` the
    retry loop below gives the place up before it sleeps and takes it again before the next request.
    """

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
        if self.held:                 # a job cancelled while waiting holds nothing, so must not release twice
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
    finish_reason: str | None = None   # "stop" = finished; "length" = cut off at max_tokens
    reasoning_tokens: int = 0          # hidden thinking tokens, if the provider reports them

    def describe(self) -> str:
        """One safe line for logs: model, finish reason and token counts (never keys or text)."""
        return (f"{self.model} | finish={self.finish_reason} | in={self.tokens_in} "
                f"out={self.tokens_out} (thinking={self.reasoning_tokens}) | {self.seconds}s")


@lru_cache
def load_models() -> dict[str, dict[str, str]]:
    """Read models.yaml once and keep it in memory."""
    with MODELS_FILE.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def resolve_model(provider: str, tier: Tier, override: str | None = None) -> str:
    """Pick the model: an explicit override wins, then the learner's per-request choice, otherwise the provider's tier from models.yaml."""
    if override:
        return override
    chosen = llm_overrides.get()
    if chosen is not None and (chosen.cheap_model if tier == "cheap" else chosen.strong_model):
        return (chosen.cheap_model if tier == "cheap" else chosen.strong_model)  # type: ignore[return-value]
    models = load_models()
    if provider not in models:
        raise LLMError(f"Provider '{provider}' is not configured yet.", "not_found")
    return models[provider][tier]


def _configured_tier(provider: str, key: str) -> Tier:
    """A per-provider tier setting from models.yaml; missing or unrecognised -> "strong"."""
    value = load_models().get(provider, {}).get(key, "strong")
    return value if value in ("cheap", "strong") else "strong"  # type: ignore[return-value]


def details_tier_for(provider: str) -> Tier:
    """Tier that writes architect module details for this provider (models.yaml `details_tier`)."""
    return _configured_tier(provider, "details_tier")


def planner_tier_for(provider: str) -> Tier:
    """Tier that writes the topic lists of the area-by-area planner for this provider (models.yaml `planner_tier`)."""
    return _configured_tier(provider, "planner_tier")


def educator_tier_for(provider: str) -> Tier:
    """Tier the educator (one call per module: `why_next` lines and vetoes) uses for this provider (models.yaml `educator_tier`)."""
    return _configured_tier(provider, "educator_tier")


def reviewer_tier_for(provider: str) -> Tier:
    """Tier the reviewer (whole-path audit) uses for this provider (models.yaml `reviewer_tier`)."""
    return _configured_tier(provider, "reviewer_tier")


async def _call_once(*, fallback: bool = False, **request) -> LLMResult:
    """Exactly one request to the provider, recorded and logged whether it works or not."""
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
    """The raw request; failures become LLMError with a kind."""
    kwargs = {
        "model": model,
        "messages": messages,
        "api_key": api_key,      # the user's key, used for this call only
        "max_tokens": max_tokens,
        "timeout": timeout,
        "num_retries": 0,        # we do our own, smarter retries below
    }
    if temperature is not None and model != GEMINI_HELIUM:
        kwargs["temperature"] = temperature
    if thinking is not None:
        kwargs["reasoning_effort"] = thinking
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    start = time.perf_counter()
    # `from None` drops the library's original error, which might echo request details.
    # Order matters: Timeout is a kind of connection error, so it is caught first.
    try:
        # LiteLLM's `timeout` limits each phase (connect/read/...), not the whole request, so a
        # reply that trickles in could outlast it. wait_for is the hard wall-clock cap.
        response = await asyncio.wait_for(litellm.acompletion(**kwargs), timeout + HARD_LIMIT_MARGIN)
    except asyncio.TimeoutError:
        raise LLMError(f"The model did not answer within {timeout:.0f}s.", "timeout") from None
    except litellm.AuthenticationError as exc:
        raise LLMError("The provider rejected this API key.", "auth", status=http_status(exc)) from None
    except litellm.NotFoundError as exc:
        raise LLMError(f"Model '{model}' was not found for this provider.", "not_found", status=http_status(exc)) from None
    except litellm.RateLimitError as exc:
        # Read the retry hint now: `from None` below drops the original error (and its text).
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
    """Retry only failures that retrying can fix, waiting longer each time. `waits`, if given, is used up as it is spent, so that several
    requests can share one allowance of retries."""
    waits = list(BACKOFF_SECONDS[patience]) if waits is None else waits
    longest = max(waits, default=0)
    while True:
        try:
            return await _call_once(fallback=fallback, **call)
        except LLMError as err:
            if err.kind == "rate_limit" and err.retry_after is not None and err.retry_after > longest:
                # Retrying inside our back-off window cannot help: stop now.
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
    """Send one chat request and return the reply text, token counts and time taken.

    thinking: None = the model's default; otherwise how hard the model should reason first.
    fallback_to_cheap: if the strong model is overloaded or times out, answer with the
    cheap model instead and mark the result fallback_used=True. Off by default. Applies to
    "unavailable", "timeout" and "quota_exhausted" (the cheap model has its own quota).
    patience: "interactive" when a user is waiting, "background" inside jobs.
    retry_waits: a list of waits to use instead of the patience's own; it is used up, so passing it again shares what is left.
    """
    chosen = llm_overrides.get()
    if chosen is not None and chosen.thinking is not None and thinking is not None:
        thinking = chosen.thinking             # the learner's level replaces the agent's, but never turns thinking on by itself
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
        if tier == "strong" and model == GEMINI_HELIUM and err.kind in BACKUP_KINDS:
            try:
                return await _call_with_retries(model=GEMINI_HELIUM_BACKUP, timeout=timeout or TIMEOUTS["strong"], waits=[],
                                                **(call | {"max_tokens": original_max_tokens, "thinking": original_thinking}))
            except LLMError as backup_err:
                if backup_err.kind in FALLBACK_KINDS:
                    err = backup_err
        if not (fallback_to_cheap and tier == "strong" and err.kind in FALLBACK_KINDS):
            raise err

    cheap_model = resolve_model(provider, "cheap")
    # Keep the caller's timeout: a big job (like a whole module's details) needs it on any model.
    result = await _call_with_retries(model=cheap_model, timeout=timeout or TIMEOUTS["cheap"], fallback=True,
                                      **(call | {"max_tokens": original_max_tokens, "thinking": original_thinking}))
    result.fallback_used = True
    return result
