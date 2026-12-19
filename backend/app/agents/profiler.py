"""
profiler.py - the learner profiler agent.

Why this file exists:
- Pass 1, ask_questions(): reads the intake and asks up to 4 follow-ups, only if something
  important is unclear. Cheap model, ~1 s, so it can run while the user waits.
- Pass 2, build_profile(): turns intake + answers into a LearnerProfile (start level per
  domain, achievable depth, time budget and feasibility, assumptions made).
Instructions live in config/prompts/; the learner's data is sent separately in tags.
LLMs judge, code computes: hour totals are calculated here, not by the model.
"""
import json

from app.llm.prompts import load_prompt
from app.llm.structured import StructuredResult, generate_structured
from app.schemas.profile import Intake, LearnerProfile, ProfilerQuestions


async def ask_questions(intake: Intake, *, provider: str, api_key: str) -> StructuredResult[ProfilerQuestions]:
    """Pass 1: follow-up questions for a vague intake (may be an empty list)."""
    return await generate_structured(
        ProfilerQuestions,
        provider=provider,
        api_key=api_key,
        system=load_prompt("profiler_questions"),
        user=f"<intake>\n{intake.model_dump_json(indent=2, exclude={'answers'})}\n</intake>",
        tier="cheap",
        max_tokens=1024,
    )


async def build_profile(
    intake: Intake, answers: dict[str, str], *, provider: str, api_key: str
) -> StructuredResult[LearnerProfile]:
    """Pass 2: the final learner profile from the intake plus any answers."""
    answers_text = (
        json.dumps(answers, indent=2, ensure_ascii=False) if answers else "(no follow-up questions were asked)"
    )
    result = await generate_structured(
        LearnerProfile,
        provider=provider,
        api_key=api_key,
        system=load_prompt("profiler"),
        user=(
            f"<intake>\n{intake.model_dump_json(indent=2, exclude={'answers'})}\n</intake>\n\n"
            f"<answers>\n{answers_text}\n</answers>"
        ),
        tier="cheap",
        max_tokens=2048,
    )

    # Code computes the numbers; the model only extracted the deadline and judged feasibility.
    profile = result.value
    profile.weekly_minutes = intake.weekly_hours * 60
    days = intake.deadline_days or profile.deadline_days
    profile.deadline_days = days
    profile.total_hours = round(intake.weekly_hours * days / 7) if days else None
    return result