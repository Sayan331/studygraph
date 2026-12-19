"""
test_profiler_questions.py - pass 1 of the profiler must not ask about what the form already answered.

The model saw hours per week = 10 in the JSON but still asked for it. The fix is two-sided: code lists the answered fields in plain words
and the prompt forbids asking about them. The model's behaviour itself is judged live; here we test what we control.
"""
from app.agents.profiler import answered_fields, questions_user_message
from app.llm.prompts import load_prompt
from app.schemas.profile import Intake


def intake(**kw):
    return Intake(topics=["RAG"], weekly_hours=10, **kw)


def test_hours_per_week_is_always_listed_as_answered():
    assert "hours per week: 10" in answered_fields(intake())


def test_optional_fields_are_listed_only_when_filled():
    empty = answered_fields(intake())
    assert not any(x.startswith(("target role", "background", "deadline", "topics already known")) for x in empty)
    full = answered_fields(intake(target_role="ML engineer", background="BTech CSE", deadline_days=60, known_topics=["python"], preferred_channels=["@3b1b"]))
    for needle in ("target role: ML engineer", "background: given", "deadline: 60 days", "topics already known: python", "preferred channels: @3b1b"):
        assert needle in full


def test_user_message_carries_every_field_and_the_do_not_ask_list():
    msg = questions_user_message(intake(target_role="ML engineer", deadline_days=30))
    assert '"weekly_hours": 10' in msg and "<already_answered>" in msg and "- hours per week: 10" in msg and "- deadline: 30 days" in msg
    assert "answers" not in msg.split("</intake>")[0]          # follow-up answers are not part of pass 1


def test_prompt_tells_the_model_not_to_ask_about_answered_fields():
    text = load_prompt("profiler_questions")
    assert "<already_answered>" in text and "Never ask about anything on that list" in text
