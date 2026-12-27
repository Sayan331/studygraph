"""
planner_prompts.py - the system prompt of each step of the area-by-area planner.

Why this file exists: several planner prompts have a {{goal}} hole that code fills, so the model never reads the rules of a goal it is not
planning for. Two prompts also have a version for a learner who says they are a beginner, and code (never the model) chooses it. Today every plan
is for ONE subject and a job interview. The prompts for an exam goal and for a job role are in config/prompts too, but nothing chooses them yet.
"""
from typing import Literal

from app.llm.prompts import load_prompt, render

Step = Literal["areas", "topics", "course_list", "editor", "priority", "links", "details", "profile", "questions"]


def system_prompt(step: Step, *, beginner: bool = False, starter: bool = False) -> str:
    """`beginner`: the learner says they are one in something the subject needs. `starter`: the topics of a starter area are asked."""
    goal = load_prompt("planner_goal_placement").strip()
    learner = "beginner" if beginner else "usual"
    if step == "areas":
        return render("planner_areas", goal=goal, start_rule=load_prompt(f"planner_areas_start_{learner}").strip())
    if step == "topics" and starter:
        return render("planner_topics", goal=goal).rstrip() + "\n\n" + load_prompt(f"planner_topics_starter_{learner}")
    if step in ("topics", "course_list", "editor", "priority"):
        return render(f"planner_{step}", goal=goal)
    if step == "links":
        return load_prompt("planner_links").strip() + "\n" + load_prompt("planner_links_common").strip()
    return load_prompt({"details": "planner_architect_details", "profile": "planner_profiler", "questions": "planner_profiler_questions"}[step])
