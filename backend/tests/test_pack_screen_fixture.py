"""
test_pack_screen_fixture.py - the answers the browser tests of the prompt pack show are exactly what the server answers.

Why this file exists:
- The browser tests mock the whole API. Here the real routes and the real build job run with the fake model, the in-memory store and made-up
  YouTube and pages, and the result must equal frontend/tests/fixtures/pack.json. One roadmap of a prepared subject and two planned ones whose
  notes come from the learner's own chat: the parts, one prompt, an answer with good and bad topics, and the parts afterwards.
- To write the file again after a change: set WRITE_FIXTURES=1 and run this test.
"""
import asyncio
import itertools
import json
import os
from pathlib import Path
from uuid import UUID

from tests import fakes_stages
from app.ingestion.embedder import FakeEmbedder
from app.pipeline import stages_runner
from tests.test_pack_routes import GOOD_VIDEO, KEY, answer, build, client, model, outside, send, store, topic, url  # noqa: F401  (pytest fixtures)

FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "pack.json"


def test_the_browser_tests_show_what_the_server_answers(store, model, outside, monkeypatch):  # noqa: F811
    numbers = itertools.count(1)                 # the same ids on every run
    monkeypatch.setattr(fakes_stages, "uuid4", lambda: UUID(int=0xC0000000_0000_4000_8000_000000000000 + next(numbers)))
    model.words = {name: [*own, *(f"{name} basics {n}" for n in range(1, 24))]
                   for name, own in (("Python", ["Decorators", "Generators", "Context managers"]), ("Databases", ["Indexing", "Transactions", "Joins"]))}
    built = build([{"name": "Alpha", "reason_from": "asked", "ticked": True}, {"name": "Python", "reason_from": "asked", "level": "beginner", "ticked": True},
                   {"name": "Databases", "reason_from": "asked", "ticked": True}], form={"in_words": "I want backend work."})
    assert built.status_code == 202, built.text
    kind, asked = store.runs[-1]
    asyncio.run(stages_runner.run_build_job(**asked, session_factory=fakes_stages.FakeSession, embedder=FakeEmbedder()))

    def read(tail=""):
        response = client().get(url(store, tail), headers=KEY)
        assert response.status_code == 200, response.text
        return response.json()

    before = read()
    part = before["stages"][0]["parts"][0]["topics"]
    stage = before["stages"][0]["stage"]
    prompt = read(f"/{stage}/1")
    first, second, third = (t["id"] for t in part[:3])
    no_video = topic(second, videos=[{"link": "https://www.youtube.com/watch?v=zzzzzzzzzzz", "title": "A video", "channel": "", "start_s": None,
                                      "end_s": None, "covers": "The idea."}])
    wrong = topic(third, note="Use <b>bold</b> here.")
    result = send(store, answer(topic(first), no_video, wrong, topic("python.invented")), stage=stage)
    assert result.status_code == 200, result.text
    assert [t["id"] for t in result.json()["added"]] == [first, second] and result.json()["fix_message"]
    assert [p["id"] for p in result.json()["videos_left_out"]] == [second] and [p["id"] for p in result.json()["problems"]] == [third]
    plan = client().get(f"/subjects/plans/{store.roadmap}", headers=KEY).json()["plan"]
    plan["job"]["id"] = "c0000000-0000-4000-8000-0000000000aa"                                    # the store numbers jobs at random
    if plan["personal"]["job_id"]:
        plan["personal"]["job_id"] = plan["job"]["id"]

    assert GOOD_VIDEO in outside.videos
    got = {"view": before, "prompt": prompt, "result": result.json(), "after": read(), "plan": plan, "ids": {"roadmap": str(store.roadmap), "stage": stage}}
    if os.environ.get("WRITE_FIXTURES"):
        FIXTURE.write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8", newline="\n")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == got
