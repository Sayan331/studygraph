"""Ask follow-up questions and build a learner profile."""
import json

from app.agents.planner_prompts import system_prompt
from app.llm.gateway import Patience
from app.llm.prompts import load_prompt
from app.llm.structured import StructuredResult, generate_structured
from app.schemas.profile import Intake, LearnerProfile, ProfilerQuestions


def answered_fields(intake: Intake) -> list[str]:
    """List the form fields already answered."""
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
    """Build the follow-up question request."""
    answered = "\n".join(f"- {line}" for line in answered_fields(intake))
    return (f"<intake>\n{intake.model_dump_json(indent=2, exclude={'answers'})}\n</intake>\n\n"
            f"<already_answered>\n{answered}\n</already_answered>")


async def ask_questions(intake: Intake, *, provider: str, api_key: str, planner: bool = False) -> StructuredResult[ProfilerQuestions]:
    """Ask follow-up questions for a vague intake."""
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
    """Build the learner profile from the intake and answers."""
    answers_text = (
        json.dumps(answers, indent=2, ensure_ascii=False) if answers else "(no follow-up questions were asked)"
    )
    user = f"<intake>\n{intake.model_dump_json(indent=2, exclude={'answers'})}\n</intake>\n\n<answers>\n{answers_text}\n</answers>"
    if planner and intake.deadline_days:                       # Compute days to the date in code.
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

    # Code computes the deadline numbers.
    profile = result.value
    profile.weekly_minutes = intake.weekly_hours * 60
    days = intake.deadline_days or profile.deadline_days
    profile.deadline_days = days
    profile.total_hours = round(intake.weekly_hours * days / 7) if days else None
    return result