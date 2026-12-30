"""
test_subject_screen_fixture.py - the answers the browser tests show are exactly what the server answers for the made-up form.

Why this file exists:
- The browser tests mock the whole API. If they invented their own answers, the screens could drift from the server. Here the real routes and the
  real job run with the fake model and the in-memory store, and the result must equal frontend/tests/fixtures/subjects.json.
- One roadmap of three subjects is followed from the start: one prepared and ready at once, one planned, one stopped at the stronger model's
  daily limit and then finished with the light model.
- To write the file again after a change: set WRITE_FIXTURES=1 and run this test.
"""
import itertools
import json
import os
from pathlib import Path
from uuid import UUID

from tests.fakes_subjects import JOB, found
from app.llm import gateway
from tests import fakes_stages
from tests.test_stages_build import STRONG, STRONG_BACKUP
from tests.test_subject_routes import build, client, find, model, plan_of, run_job, store  # noqa: F401  (pytest fixtures)

FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "subjects.json"


def test_the_browser_tests_show_what_the_server_answers(store, model, monkeypatch):  # noqa: F811
    numbers = itertools.count(1)                 # the same ids on every run
    monkeypatch.setattr(fakes_stages, "uuid4", lambda: UUID(int=0xB0000000_0000_4000_8000_000000000000 + next(numbers)))
    model.answers["SubjectsAnswer"] = {"subjects": [
        found("Python", "REST APIs in Python", level="beginner", level_quote="my Python is basic"),
        found("Alpha", "retrieval pipelines"), found("Alphy", "Experience with retrieval"),
        found("Operating Systems", "operating systems"), found("Astrology", "reads the stars"),
        found("System Design", "", usual_for="backend engineer")]}
    form = {"goal": "job_switch", "job_description": JOB + " Mail hr@example.com.", "in_words": "my Python is basic",
            "wanted": ["Databases"]}
    subjects_found = find(form).json()
    jd_answer = model.answers["SubjectsAnswer"]
    model.answers["SubjectsAnswer"] = {"subjects": [found(name, "", usual_for="full stack developer") for name in
                                                    ("JavaScript", "Data Structures and Algorithms", "Databases", "Web Development",
                                                     "Computer Networks", "Operating Systems")]}
    found_role = find({"in_words": "I want a full stack developer job"}).json()
    model.answers["SubjectsAnswer"] = jd_answer

    model.words = {name: [*own, "Connectionpools", *(f"{name}extra{n}" for n in range(23))]
                   for name, own in (("Python", ["Decorators", "Generators"]), ("Databases", ["Indexing", "Transactions"]))}
    model.answers["PersonalAnswer"] = lambda user: (
        {"raised": [{"topic": "two", "quote": "REST APIs in Python"}],
         "added": [{"title": "Connection pooling", "quote": "relational databases", "needs": ["one"]}]}
        if "<subject>\nZeta Alpha" in user else {"raised": [], "added": []})
    response = build([{"name": "Alpha", "reason_from": "job_description", "quote": "retrieval pipelines", "ticked": True},
                      {"name": "Python", "reason_from": "job_description", "quote": "REST APIs in Python", "level": "beginner", "ticked": True},
                      {"name": "Databases", "reason_from": "asked", "ticked": True},
                      {"name": "Operating Systems", "reason_from": "job_description", "quote": "operating systems", "ticked": False}],
                     form=form | {"known_topics": ["Flimmet"]})
    assert response.status_code == 202, response.text
    plan_queued = plan_of(store)

    asking = []                                  # the model of the request being answered
    answer = model.request

    async def request(**kwargs):
        asking.append(kwargs["model"])
        return await answer(**kwargs)

    monkeypatch.setattr(gateway, "_request", request)
    model.script = lambda step, user: "quota_exhausted" if step == "ConceptOutline" and asking[-1] in {STRONG, STRONG_BACKUP} else None
    run_job(store)
    plan_paused = plan_of(store)
    assert [s["state"] for s in plan_paused["subjects"]] == ["ready", "ready", "paused", "not_chosen"] and plan_paused["pause"] == "strong"
    assert plan_paused["personal"]["state"] == "done"            # nothing is running, so nothing is said to be "being added"

    model.script = lambda step, user: None
    assert client().post(f"/subjects/plans/{store.roadmap}/continue", json={"light": True}, headers={"X-LLM-Key": "k"}).status_code == 202
    run_job(store)
    store.intake = json.dumps(json.loads(store.intake) | {"deadline_days": 7, "weekly_hours": 2})     # a date a week away
    plan = plan_of(store)
    assert [s["state"] for s in plan["subjects"]] == ["ready", "ready", "ready", "not_chosen"] and plan["subjects"][2]["shared"]
    failed = json.loads(json.dumps(plan))
    failed["personal"] = {"state": "failed", "raised": 0, "added": 0, "job_id": plan["job"]["id"], "error": "The model is busy."}
    failed["can_continue"] = True

    title = {c["title"]: str(c["id"]) for c in store.concepts}
    got = {"found": subjects_found, "found_role": found_role, "built": response.json(), "plan_queued": plan_queued,
           "plan_paused": plan_paused, "plan": plan, "plan_failed": failed,
           "ids": {"roadmap": str(store.roadmap), "raised": title["Flimmet"], "extra": title["Connection pooling"]}}
    if os.environ.get("WRITE_FIXTURES"):
        FIXTURE.write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8", newline="\n")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == got
