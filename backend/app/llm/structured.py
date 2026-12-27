"""
structured.py - ask an LLM for JSON and get back a validated Pydantic object.

Why this file exists:
- Agents need data, not prose. This shows the model the exact JSON Schema of the class we
  want, parses its reply, and validates it with Pydantic.
- If the reply is broken (bad JSON, missing fields, broken references), the specific problems
  are sent back to the model ONCE to fix. A second failure raises LLMError(kind="bad_output")
  rather than letting half-valid data into the system.
- A reply cut off at max_tokens (finish_reason "length") raises kind="truncated" at once, with
  NO repair call: the repair prompt would contain the cut-off text, grow the input, and hit the
  same limit again, burning a slow strong request.
- A caller can ask for more than one try (`attempts`). A new try starts from the original question, after
  a wrong answer (also the repair failed), a cut-off one (with more room) or a timeout. Default: one try.
- Every LLM call made is returned too, so callers can count tokens and time.
"""
import json
import logging
import re
from dataclasses import dataclass
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from app.llm.gateway import LLMError, LLMResult, Patience, Thinking, Tier, complete

T = TypeVar("T", bound=BaseModel)

log = logging.getLogger("studygraph.llm")
AGAIN_KINDS = {"bad_output", "truncated", "timeout"}      # a fresh try can fix these; overloads are retried by the gateway itself

# Some models wrap JSON in ```json ... ``` despite being told not to; strip that.
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


@dataclass
class StructuredResult(Generic[T]):
    value: T
    calls: list[LLMResult]

    @property
    def tokens_in(self) -> int:
        return sum(c.tokens_in for c in self.calls)

    @property
    def tokens_out(self) -> int:
        return sum(c.tokens_out for c in self.calls)

    @property
    def seconds(self) -> float:
        return round(sum(c.seconds for c in self.calls), 1)

    @property
    def fallback_used(self) -> bool:
        return any(c.fallback_used for c in self.calls)


def _parse(text: str) -> object:
    return json.loads(_FENCE.sub("", text.strip()))


def _describe(exc: Exception) -> str:
    """Turn a parsing or validation error into short lines the model can act on."""
    if isinstance(exc, ValidationError):
        lines = []
        for err in exc.errors()[:20]:
            where = ".".join(str(part) for part in err["loc"]) or "(whole object)"
            lines.append(f"- {where}: {err['msg']}")
        return "\n".join(lines)
    return f"- Not valid JSON: {exc}"


async def generate_structured(schema: type[T], *, attempts: int = 1, max_tokens: int = 4096, **kwargs) -> StructuredResult[T]:
    """Ask for JSON matching `schema`, at most `attempts` times; each try validates and repairs once. See `_ask` for the other arguments."""
    for attempt in range(1, attempts):
        try:
            return await _ask(schema, max_tokens=max_tokens, **kwargs)
        except LLMError as err:
            if err.kind not in AGAIN_KINDS:
                raise
            log.warning("try %d of %d for %s failed (%s), asking again", attempt, attempts, schema.__name__, err.kind)
            if err.kind == "truncated":
                max_tokens = max_tokens * 3 // 2
    return await _ask(schema, max_tokens=max_tokens, **kwargs)


async def _ask(
    schema: type[T],
    *,
    provider: str,
    api_key: str,
    system: str,
    user: str,
    tier: Tier = "cheap",
    model_override: str | None = None,
    thinking: Thinking | None = None,
    max_tokens: int = 4096,
    timeout: float | None = None,
    fallback_to_cheap: bool = False,
    patience: Patience = "interactive",
    retry_waits: list[float] | None = None,
) -> StructuredResult[T]:
    """Ask for JSON matching `schema`; validate; repair once if needed."""
    schema_text = json.dumps(schema.model_json_schema(), separators=(",", ":"))
    messages = [
        {
            "role": "system",
            "content": (
                f"{system}\n\n"
                "Reply with ONE JSON object only: no prose, no code fences. "
                f"It must match this JSON Schema:\n{schema_text}"
            ),
        },
        {"role": "user", "content": user},
    ]

    calls: list[LLMResult] = []
    for attempt in (1, 2):
        result = await complete(
            provider=provider,
            api_key=api_key,
            messages=messages,
            tier=tier,
            model_override=model_override,
            json_mode=True,
            thinking=thinking,
            max_tokens=max_tokens,
            timeout=timeout,
            fallback_to_cheap=fallback_to_cheap,
            patience=patience,
            retry_waits=retry_waits,
        )
        calls.append(result)
        if result.finish_reason == "length":
            raise LLMError(
                f"The model's reply was cut off at the {max_tokens}-token limit "
                f"({result.reasoning_tokens} of {result.tokens_out} output tokens were hidden thinking). "
                "Raise max_tokens or lower the thinking level.",
                "truncated",
            )
        try:
            return StructuredResult(value=schema.model_validate(_parse(result.text)), calls=calls)
        except (json.JSONDecodeError, ValidationError) as exc:
            problems = _describe(exc)
            if attempt == 2:
                raise LLMError(
                    f"The model's answer did not match the expected format after one repair attempt:\n{problems}",
                    "bad_output",
                ) from None
            # Show the model its own answer and exactly what was wrong with it.
            messages = messages + [
                {"role": "assistant", "content": result.text},
                {
                    "role": "user",
                    "content": f"Your JSON had these problems:\n{problems}\n"
                               "Return the corrected, complete JSON object only.",
                },
            ]

    raise LLMError("Structured generation failed.", "bad_output")  # not reached