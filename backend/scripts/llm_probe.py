"""
llm_probe.py - measure how fast and reliable LLM models are with a given key.

Why this file exists:
- Bug showed free-tier models can queue or return 503, so we choose models with data.
- Tests each model twice (one fast run could be luck) with no retries and a long timeout.
The key is typed in hidden (not shown, not saved, not in terminal history).

Run from backend/ with the venv active:
    python scripts/llm_probe.py gemini/gemini-3.5-flash gemini/gemini-2.5-flash
With no model names it tests the two models in config/models.yaml for Gemini.
"""
import asyncio
import getpass
import sys
import time

import litellm

PROMPT = [{"role": "user", "content": "Reply with exactly: StudyGraph key OK"}]
DEFAULT_MODELS = ["gemini/gemini-flash-lite-latest", "gemini/gemini-flash-latest"]


async def probe(model: str, run: int, key: str) -> None:
    start = time.perf_counter()
    try:
        r = await litellm.acompletion(
            model=model, messages=PROMPT, api_key=key, timeout=120, num_retries=0, max_tokens=256
        )
        took = time.perf_counter() - start
        print(f"{model} run {run}: OK in {took:.1f}s | reply={r.choices[0].message.content!r} "
              f"| out_tokens={r.usage.completion_tokens}")
    except Exception as exc:
        took = time.perf_counter() - start
        safe = str(exc).replace(key, "***")[:200]   # never print the key
        print(f"{model} run {run}: FAILED after {took:.1f}s | {type(exc).__name__}: {safe}")


async def main() -> None:
    models = sys.argv[1:] or DEFAULT_MODELS
    key = getpass.getpass("Gemini key (hidden as you paste): ").strip()
    for model in models:
        for run in (1, 2):
            await probe(model, run, key)


asyncio.run(main())