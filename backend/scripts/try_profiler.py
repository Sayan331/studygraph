"""
try_profiler.py - run the learner profiler by hand on a sample learner.

Run from backend/ with the venv active:  python -m scripts.try_profiler
(-m makes Python treat backend/ as the starting folder, so `import app` works.)
"""
import asyncio

from app.agents.profiler import ask_questions, build_profile
from app.schemas.profile import Intake
from scripts.devkey import get_key

SAMPLE = Intake(
    topics=["machine learning and AI"],
    goal="placement",
    target_role="ML engineer",
    background="BA in English literature. No programming yet.",
    weekly_hours=12,
)


async def main() -> None:
    key = get_key("gemini")

    q = await ask_questions(SAMPLE, provider="gemini", api_key=key)
    print("\nFOLLOW-UP QUESTIONS:")
    answers = {}
    for question in q.value.questions:
        answers[question] = input(f"- {question}\n  your answer> ")

    p = await build_profile(SAMPLE, answers, provider="gemini", api_key=key)
    print("\nLEARNER PROFILE:")
    print(p.value.model_dump_json(indent=2))
    print(f"\n{len(q.calls) + len(p.calls)} LLM calls, {q.seconds + p.seconds:.1f}s in total")


asyncio.run(main())