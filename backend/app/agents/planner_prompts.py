"""Build system prompts for area-by-area planning."""
from typing import Literal

from app.llm.prompts import load_prompt, render

Step = Literal["areas", "topics", "course_list", "editor", "priority", "links", "same_lesson", "details", "profile", "questions"]


def system_prompt(step: Step, *, beginner: bool = False, starter: bool = False) -> str:
    """Build the system prompt for one planning step."""
    goal = load_prompt("planner_goal_placement").strip()
    learner = "beginner" if beginner else "usual"
    if step == "areas":
        return render("planner_areas", goal=goal, start_rule=load_prompt(f"planner_areas_start_{learner}").strip())
    if step == "topics" and starter:
        return render("planner_topics", goal=goal).rstrip() + "\n\n" + load_prompt(f"planner_topics_starter_{learner}")
    if step == "same_lesson":
        return load_prompt("planner_same_lesson")
    if step in ("topics", "course_list", "editor", "priority"):
        return render(f"planner_{step}", goal=goal)
    if step == "links":
        return load_prompt("planner_links").strip() + "\n" + load_prompt("planner_links_common").strip()
    return load_prompt({"details": "planner_architect_details", "profile": "planner_profiler", "questions": "planner_profiler_questions"}[step])
