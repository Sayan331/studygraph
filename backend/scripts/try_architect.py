"""
try_architect.py - run profiler -> market analyst -> architect on one topic, by hand.

Run from backend/ with the venv active:  python -m scripts.try_architect
Prints progress while the architect works (outline, then details per module), then the
concept graph in study order, and saves the full JSON to scripts/output/.
Pick "anthropic" as the provider to compare Claude with Gemini on the same input.
Also asks which tier writes the module details (strong / cheap) so the two can be compared.
If the run fails part-way, the finished work is saved to scripts/output/architect_partial_*.json
and the next run with the same answers resumes from it instead of starting again.
"""
import asyncio
import json
from pathlib import Path

from app.agents.architect import ArchitectProgress, PartialGraphError, build_graph, study_order
from app.agents.market_analyst import analyse
from app.agents.profiler import build_profile
from app.schemas.profile import Intake
from scripts.devkey import get_key

OUTPUT_DIR = Path(__file__).resolve().parent / "output"


def ask(prompt: str, default: str) -> str:
    return input(f"{prompt} [{default}]> ").strip() or default


async def main() -> None:
    provider = ask("Provider (gemini / anthropic)", "gemini")
    key = get_key(provider)
    topic = ask("Topic", "retrieval-augmented generation (RAG)")
    role = ask("Target role", "ML engineer")
    background = ask("Background", "Final-year BTech CSE, comfortable with Python, took one ML course")
    weekly = int(ask("Weekly hours", "15"))
    days = ask("Days until interview (0 = no deadline)", "0")
    details_tier = ask("Tier for module details (strong / cheap)", "strong")

    intake = Intake(
        topics=[topic], target_role=role, background=background,
        weekly_hours=weekly, deadline_days=int(days) or None,
    )

    print("\n1/3 Learner profiler...")
    profile = (await build_profile(intake, {}, provider=provider, api_key=key)).value
    print(f"    depth={profile.target_depth}, feasibility={profile.feasibility}, hours={profile.total_hours}")

    print("2/3 Market analyst...")
    market = (await analyse(topic, role, provider=provider, api_key=key)).value
    print(f"    {len(market.skills)} skills")

    partial_file = OUTPUT_DIR / f"architect_partial_{provider}.json"
    resume = None
    if partial_file.is_file():
        saved = json.loads(partial_file.read_text(encoding="utf-8"))
        if saved["intake"] == intake.model_dump(mode="json") and saved["details_tier"] == details_tier:
            resume = ArchitectProgress.model_validate(saved["progress"])
            print("    (found saved progress from an earlier run with the same answers: resuming)")

    print(f"3/3 Architect (outline, then {details_tier}-tier details per module; 2-5 minutes on the free tier)...")
    try:
        r = await build_graph(
            intake, profile, market, provider=provider, api_key=key, details_tier=details_tier,
            on_progress=lambda message: print(f"    {message}"), resume=resume,
        )
    except PartialGraphError as err:
        OUTPUT_DIR.mkdir(exist_ok=True)
        partial_file.write_text(json.dumps({
            "intake": intake.model_dump(mode="json"), "details_tier": details_tier,
            "progress": json.loads(err.progress.model_dump_json()),
        }), encoding="utf-8")
        print(f"\nFAILED ({err.kind}): {err}")
        print(f"Finished modules saved to {partial_file}; run again later to resume.")
        return
    partial_file.unlink(missing_ok=True)
    graph = r.value

    by_slug = {c.slug: c for c in graph.concepts}
    titles = {m.slug: m.title for m in graph.modules}
    models = sorted({c.model for c in r.calls})
    print(f"\n{len(graph.modules)} modules, {len(graph.concepts)} concepts, {len(graph.edges)} edges"
          f" | models={', '.join(models)}{' (FALLBACK USED)' if r.fallback_used else ''}"
          f" | {len(r.calls)} LLM calls, {r.seconds}s of model time, {r.tokens_out} tokens out\n")
    for i, call in enumerate(r.calls, 1):
        print(f"  call {i}: {call.describe()}")

    current = None
    for i, slug in enumerate(study_order(graph), 1):
        c = by_slug[slug]
        if c.module != current:
            current = c.module
            print(f"\n== {titles[current]} ==")
        print(f"{i:>3}. [{c.level[:4]}] {c.title}  ({c.est_minutes} min, weight {c.market_weight:.2f})")

    planned = sum(c.est_minutes for c in graph.concepts) / 60
    budget = f" of {profile.total_hours} h available" if profile.total_hours else ""
    print(f"\nPlanned study time: {planned:.1f} h{budget}")

    sample = next((c for c in graph.concepts if c.interview_questions), graph.concepts[0])
    print(f"\nSAMPLE CONCEPT: {sample.title}\n  Why: {sample.why_it_matters}\n  Relates: {sample.relates_to_summary}")
    for q in sample.interview_questions:
        print(f"  Q: {q.question}")
        for f in q.follow_ups:
            print(f"     follow-up: {f}")

    OUTPUT_DIR.mkdir(exist_ok=True)
    out = OUTPUT_DIR / f"graph_{provider}_details-{details_tier}.json"
    out.write_text(graph.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nFull graph saved to {out}")


asyncio.run(main())