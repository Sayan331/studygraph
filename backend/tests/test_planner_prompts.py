"""
test_planner_prompts.py - the new planner's prompts load complete, and nothing the OLD planner sends to a model has changed.

Why the second part: the old planner is what the new one is compared against, so its prompts and answer shapes must stay exactly as they are
until that comparison is done. If a change here is wanted, update the fingerprint in the same commit and say why.
"""
import hashlib
import json
import re

import pytest

from app.agents.planner_prompts import system_prompt
from app.llm.prompts import load_prompt
from app.schemas.graph import ConceptOutline, MarketSnapshot, ModuleDetails
from app.schemas.profile import LearnerProfile, ProfilerQuestions

STEPS = ["areas", "topics", "course_list", "editor", "priority", "links", "details", "profile", "questions"]


@pytest.mark.parametrize("step", STEPS)
def test_every_step_has_a_complete_prompt(step):
    text = system_prompt(step)
    assert len(text) > 100 and "{{" not in text


def test_a_plan_gets_the_interview_goal_and_the_one_subject_scope():
    assert "The plan is for one subject." in system_prompt("areas")
    assert all("The goal is a job interview." in system_prompt(s) and "GATE" not in system_prompt(s)
               for s in ("areas", "topics", "course_list", "editor", "priority"))


def test_code_chooses_the_beginner_version_of_the_two_prompts_that_have_one():
    usual, beginner = system_prompt("areas"), system_prompt("areas", beginner=True)
    assert "3. The learner has the usual background." in usual and "says that they are a beginner" not in usual
    assert "3. The learner says that they are a beginner" in beginner and "has the usual background." not in beginner
    assert usual.index("2. Only this subject.") < usual.index("3. The learner") < usual.index("4. Each half")
    plain = system_prompt("topics")
    assert "starter area" not in plain and system_prompt("topics", beginner=True) == plain
    refresh, start = system_prompt("topics", starter=True), system_prompt("topics", starter=True, beginner=True)
    assert refresh.startswith(plain.rstrip()) and start.startswith(plain.rstrip())
    assert "Write at most 5 topics." in refresh and "Write at most 10 topics." in start


@pytest.mark.parametrize("step", ["areas", "topics", "course_list", "editor", "priority"])
def test_no_planning_prompt_names_a_size_for_the_whole_plan(step):
    """The hours and the number of topics are counted by code. A model that hears a target pads or cuts to reach it."""
    text = system_prompt(step).lower()
    assert "hour" not in text and not re.search(r"\d{2,} (topics|concepts)\b", text)


def test_the_topic_lists_ask_for_the_whole_of_a_course_and_not_only_what_the_area_line_names():
    assert "Neither the line nor <headings> is the full list." in system_prompt("topics")
    assert "full course" in system_prompt("topics") and "full course" in system_prompt("course_list")


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@pytest.mark.parametrize("name,fingerprint", [
    ("architect_outline", "99ee4156e7496dbb"), ("architect_details", "a9c10bcb8bcea2c9"), ("profiler", "74d34d8cfbb8f0fd"),
    ("profiler_questions", "227626ff48239673"), ("market_analyst", "fcfabfaeecee1dc0"), ("market_analyst_web", "dbdd56204e4ff518"),
])
def test_the_old_prompts_are_unchanged(name, fingerprint):
    assert _short_hash(load_prompt(name)) == fingerprint


@pytest.mark.parametrize("schema,fingerprint", [
    (ConceptOutline, "062355ab2a0b0241"), (ModuleDetails, "7815b4ae75a5e95a"), (MarketSnapshot, "1a00b58fbd0a68df"),
    (LearnerProfile, "c30731a21b502ad5"), (ProfilerQuestions, "bef2e3dc880b38c0"),
])
def test_the_old_answer_shapes_are_unchanged(schema, fingerprint):
    assert _short_hash(json.dumps(schema.model_json_schema(), separators=(",", ":"))) == fingerprint
