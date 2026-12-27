"""
test_subject_screen_fixture.py - the answers the browser tests show are exactly what the server answers for the made-up form.

Why this file exists:
- The browser tests mock the whole API. If they invented their own answers, the screens could drift from the server. Here the real routes and the
  real job run with the fake model and the in-memory store, and the result must equal frontend/tests/fixtures/subjects.json.
- To write the file again after a change: set WRITE_FIXTURES=1 and run this test.
"""
import json
import os
from pathlib import Path
from uuid import UUID

from app.db import core_repo, subjects_repo
from tests.fakes_subjects import JOB, found
from tests.test_subject_routes import KEY, TOPICS, build, client, find, model, run_job, store  # noqa: F401  (pytest fixtures)

FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "subjects.json"


def fixed(n: int) -> UUID:
    return UUID(int=0xB0000000_0000_4000_8000_000000000000 + n)


def test_the_browser_tests_show_what_the_server_answers(store, model, monkeypatch):  # noqa: F811
    store.roadmap, store.job = fixed(1), fixed(2)
    for i, topic in enumerate(TOPICS):
        monkeypatch.setitem(topic, "id", fixed(10 + i))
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

    response = build([{"name": "Alpha", "reason_from": "job_description", "quote": "retrieval pipelines", "ticked": True},
                      {"name": "Python", "reason_from": "job_description", "quote": "REST APIs in Python", "level": "beginner", "ticked": True},
                      {"name": "Databases", "reason_from": "asked", "ticked": False}], "Alpha", form=form | {"known_topics": ["Flimmet"]})
    assert response.status_code == 202
    model.answers["PersonalAnswer"] = {"raised": [{"topic": "two", "quote": "REST APIs in Python"}],
                                       "added": [{"title": "Connection pooling", "quote": "relational databases", "needs": ["one"]}]}
    run_job(store, model)

    async def notes_of(_s, _rid):
        checked = store.applied[0][0]
        notes = {str(TOPICS[1]["id"]): [checked.raised["two"].note("raised"), store.notes[0][1]],
                 str(fixed(20)): [checked.added[0].why.note("extra")]}
        return notes, [str(t["id"]) for t in TOPICS], fixed(30)

    monkeypatch.setattr(subjects_repo, "notes_of", notes_of)
    plan = client().get(f"/subjects/plans/{store.roadmap}", headers=KEY).json()
    failed = json.loads(json.dumps(plan))
    failed["plan"]["personal"] = {"state": "failed", "raised": 0, "added": 0, "job_id": str(store.job), "error": "The model is busy."}

    got = {"found": subjects_found, "found_role": found_role, "built": response.json(), "plan": plan, "plan_failed": failed,
           "ids": {"roadmap": str(store.roadmap), "raised": str(TOPICS[1]["id"]), "other": str(TOPICS[0]["id"]), "extra": str(fixed(20)),
                   "extra_module": str(fixed(30))}}
    if os.environ.get("WRITE_FIXTURES"):
        FIXTURE.write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8", newline="\n")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == got
