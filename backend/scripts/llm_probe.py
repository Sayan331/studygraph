
import asyncio
import sys
import time

import litellm

from scripts.devkey import get_key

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
        safe = str(exc).replace(key, "***")[:200]
        print(f"{model} run {run}: FAILED after {took:.1f}s | {type(exc).__name__}: {safe}")


async def main() -> None:
    models = sys.argv[1:] or DEFAULT_MODELS
    key = get_key("gemini")
    for model in models:
        for run in (1, 2):
            await probe(model, run, key)


asyncio.run(main())