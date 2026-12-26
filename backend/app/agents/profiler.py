"""
profiler.py - the learner profiler agent.

Why this file exists:
- Pass 1, ask_questions(): reads the intake and asks up to 4 follow-ups, only if something
  important is unclear. Cheap model, ~1 s, so it can run while the user waits.
- Pass 2, build_profile(): turns intake + answers into a LearnerProfile (start level per
  domain, achievable depth, time budget and feasibility, assumptions made).
Instructions live in config/prompts/; the learner's data is sent separately in tags. With `planner=True` the area-by-area planner's own
versions of the two prompts are used.
LLMs judge, code computes: hour totals are calculated here, not by the model.
"""
import json

from app.agents.planner_prompts import system_prompt
from app.llm.gateway import Patience
from app.llm.prompts import load_prompt
from app.llm.structured import StructuredResult, generate_structured
from app.schemas.profile import Intake, LearnerProfile, ProfilerQuestions


def answered_fields(intake: Intake) -> list[str]:
    """Plain-words list of what the form already answered, computed in code (the model asked for hours per week the form had)."""
    out = [f"topics: {', '.join(intake.topics)}", f"goal: {intake.goal}", f"hours per week: {intake.weekly_hours}"]
    if intake.target_role.strip():
        out.append(f"target role: {intake.target_role.strip()}")
    if intake.background.strip():
        out.append("background: given")
    if intake.deadline_days:
        out.append(f"deadline: {intake.deadline_days} days")
    if intake.known_topics:
        out.append(f"topics already known: {', '.join(intake.known_topics)}")
    if intake.preferred_channels:
        out.append(f"preferred channels: {', '.join(intake.preferred_channels)}")
    return out


def questions_user_message(intake: Intake) -> str:
    """The user message of pass 1: every intake field, plus the list of fields that must not be asked about again."""
    answered = "\n".join(f"- {line}" for line in answered_fields(intake))
    return (f"<intake>\n{intake.model_dump_json(indent=2, exclude={'answers'})}\n</intake>\n\n"
            f"<already_answered>\n{answered}\n</already_answered>")


async def ask_questions(intake: Intake, *, provider: str, api_key: str, planner: bool = False) -> StructuredResult[ProfilerQuestions]:
    """Pass 1: follow-up questions for a vague intake (may be an empty list)."""
    return await generate_structured(
        ProfilerQuestions,
        provider=provider,
        api_key=api_key,
        system=system_prompt("questions") if planner else load_prompt("profiler_questions"),
        user=questions_user_message(intake),
        tier="cheap",
        max_tokens=1024,
    )


async def build_profile(
    intake: Intake, answers: dict[str, str], *, provider: str, api_key: str, patience: Patience = "interactive",
    planner: bool = False, attempts: int = 1,
) -> StructuredResult[LearnerProfile]:
    """Pass 2: the final learner profile from the intake plus any answers. patience: "background" inside a job."""
    answers_text = (
        json.dumps(answers, indent=2, ensure_ascii=False) if answers else "(no follow-up questions were asked)"
    )
    user = f"<intake>\n{intake.model_dump_json(indent=2, exclude={'answers'})}\n</intake>\n\n<answers>\n{answers_text}\n</answers>"
    if planner and intake.deadline_days:                       # hours until the date, so the model does not calculate them
        user += f"\n\n<time_budget>{round(intake.weekly_hours * intake.deadline_days / 7)} hours</time_budget>"
    result = await generate_structured(
        LearnerProfile,
        provider=provider,
        api_key=api_key,
        system=system_prompt("profile") if planner else load_prompt("profiler"),
        user=user,
        tier="cheap",
        max_tokens=2048,
        patience=patience,
        attempts=attempts,
    )

    # Code computes the numbers; the model only extracted the deadline and judged feasibility.
    profile = result.value
    profile.weekly_minutes = intake.weekly_hours * 60
    days = intake.deadline_days or profile.deadline_days
    profile.deadline_days = days
    profile.total_hours = round(intake.weekly_hours * days / 7) if days else None
    return result