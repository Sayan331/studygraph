"""
compare_details_tiers.py - same outline, module details written by the strong tier and by the
cheap tier, then a side-by-side table. Answers: "can details move to the cheap tier?"

Why this file exists:
- Cheap details would cut strong-tier requests by most of a roadmap's calls (daily cap),
  but only if quality holds. A fair test needs ONE outline and two ways of writing details.
- Fallback is switched off, so a tier problem is an error, never a silent model swap.

Run from backend/ with the venv active:  python -m scripts.compare_details_tiers
Needs the strong model's quota, about 8-10 strong requests in all. The outline is saved to
scripts/output/ab_outline.json and reused on a re-run (add --fresh to make a new one).
Saves scripts/output/ab_details-strong.json and ab_details-cheap.json.
"""
import asyncio
import json
import re
import statistics as st
import sys
import time
from pathlib import Path

from app.agents.architect import ArchitectProgress, PartialGraphError, build_graph, build_outline
from app.agents.market_analyst import analyse
from app.agents.profiler import build_profile
from app.llm.gateway import LLMError
from app.schemas.graph import ConceptOutline
from app.schemas.profile import Intake
from scripts.devkey import get_key

OUT = Path(__file__).resolve().parent / "output"
INTAKE = Intake(
    topics=["retrieval-augmented generation (RAG)"], target_role="ML engineer",
    background="Final-year BTech CSE, comfortable with Python, took one ML course", weekly_hours=15,
)
BUNDLE = re.compile(r"\b(and|&|vs\.?|/)\b", re.IGNORECASE)


def metrics(graph, seconds: float, calls) -> dict[str, object]:
    """Numbers only code can count; reading the questions is still a human job."""
    cs = graph.concepts
    qs = [q for c in cs for q in c.interview_questions]
    n = max(1, len(qs))
    return {
        "models": ", ".join(sorted({c.model for c in calls})),
        "wall seconds": round(seconds),
        "LLM calls": len(calls),
        "tokens out": sum(c.tokens_out for c in calls),
        "thinking tokens": sum(c.reasoning_tokens for c in calls),
        "calls cut off (length)": sum(1 for c in calls if c.finish_reason == "length"),
        "questions/concept": round(len(qs) / len(cs), 2),
        "concepts with 0 questions": sum(1 for c in cs if not c.interview_questions),
        "follow-ups/question": round(sum(len(q.follow_ups) for q in qs) / n, 2),
        "strong-answer points/question": round(sum(len(q.strong_answer_includes) for q in qs) / n, 2),
        "key terms/concept": round(st.mean(len(c.key_terms) for c in cs), 1),
        "description chars": round(st.mean(len(c.description) for c in cs)),
        "why-it-matters chars": round(st.mean(len(c.why_it_matters) for c in cs)),
    }


async def main() -> None:
    key = get_key("gemini")
    OUT.mkdir(exist_ok=True)

    print("Profiler and market analyst (cheap)...")
    profile = (await build_profile(INTAKE, {}, provider="gemini", api_key=key)).value
    market = (await analyse(INTAKE.topics[0], INTAKE.target_role, provider="gemini", api_key=key)).value

    outline_file = OUT / "ab_outline.json"
    if outline_file.is_file() and "--fresh" not in sys.argv:
        outline = ConceptOutline.model_validate_json(outline_file.read_text(encoding="utf-8"))
        print(f"Reusing saved outline ({len(outline.concepts)} concepts); use --fresh for a new one.")
    else:
        print("Outline on the STRONG tier (no fallback)...")
        try:
            outline, calls = await build_outline(
                INTAKE, profile, market, provider="gemini", api_key=key, allow_fallback=False)
        except LLMError as err:
            raise SystemExit(f"Could not make a strong outline ({err.kind}): {err}\nNothing to compare yet.") from None
        outline_file.write_text(outline.model_dump_json(indent=2), encoding="utf-8")
        print(f"Outline: {len(outline.modules)} modules, {len(outline.concepts)} concepts "
              f"(models: {', '.join(sorted({c.model for c in calls}))})")
        for i, call in enumerate(calls, 1):
            print(f"  outline call {i}: {call.describe()}")

    results: dict[str, dict[str, object]] = {}
    for tier in ("strong", "cheap"):
        print(f"Details on the {tier.upper()} tier...")
        start = time.perf_counter()
        try:
            r = await build_graph(
                INTAKE, profile, market, provider="gemini", api_key=key, details_tier=tier,
                resume=ArchitectProgress(outline=outline), allow_fallback=False,
                on_progress=lambda m: print(f"    {m}"),
            )
        except PartialGraphError as err:
            print(f"  {tier} FAILED ({err.kind}): {err}")
            continue
        results[tier] = metrics(r.value, time.perf_counter() - start, r.calls)
        (OUT / f"ab_details-{tier}.json").write_text(r.value.model_dump_json(indent=2), encoding="utf-8")

    if len(results) < 2:
        raise SystemExit("Only one tier finished; no comparison. Re-run later.")
    print(f"\n{'':32}{'strong':>22}{'cheap':>22}")
    for name in results["strong"]:
        print(f"{name:32}{str(results['strong'][name]):>22}{str(results['cheap'][name]):>22}")
    print("\nNow READ the same concepts in both files (ab_details-strong.json / -cheap.json):"
          " counts do not show whether the questions are correct.")
    print(json.dumps({"outline_concepts": len(outline.concepts)}))


if __name__ == "__main__":   # so importing INTAKE or metrics does not start a live run
    asyncio.run(main())
