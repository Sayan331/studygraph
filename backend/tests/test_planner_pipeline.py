"""
test_planner_pipeline.py - whole planning jobs with NEW_PLANNER on, with a fake model and a fake database (see fakes_planner.py).

What is checked: every step runs once; a job stopped after any saved step, or failing at any request, is retried without asking a finished
step again and ends with the same roadmap; a wrong or cut-off answer is asked for again a set number of times and then fails the job by name;
a half-written plan is never shown as finished; and a retry keeps the planner that started the job.
"""
import asyncio
import json
from collections import Counter
from types import SimpleNamespace

import pytest

from app.agents import area_planner
from app.agents.planner_prompts import system_prompt
from app.api import roadmaps
from app.llm import gateway
from app.llm.prompts import load_prompt
from app.limits import get_limits
from app.pipeline import runner
from app.schemas.profile import Intake
from tests.fakes_planner import AREAS, FakeDB, FakeModel, Stop

ATTEMPTS = 2                                    # limits.yaml planner.step_attempts
STEPS = ["profile", "market", "areas", "topics", "course", "merge", "priority", "links", "details"]


@pytest.fixture(autouse=True)
def small_requests(monkeypatch):
    """Small batches, so that merging, ranking and the module text each take several requests and can be stopped between them."""
    limits = get_limits()
    planner = limits.planner.model_copy(update={"priority_groups_per_call": 6, "details_batch": 5, "merge_pairs_per_call": 10})
    monkeypatch.setattr(area_planner, "get_limits", lambda: limits.model_copy(update={"planner": planner}))


def make(monkeypatch, *, new_planner: bool = True, intake: Intake | None = None) -> tuple[FakeDB, FakeModel]:
    db, model = FakeDB(intake), FakeModel()
    db.install(monkeypatch, model, new_planner=new_planner)
    return db, model


def asked(model: FakeModel) -> Counter:
    """How often each question got a usable answer. A question = the step and exactly what was sent."""
    return Counter((r["step"], r["user"]) for r in model.requests if r["ok"])


def shape(db: FakeDB) -> str:
    """Everything the learner would see of a finished plan."""
    return json.dumps([db.graph.model_dump(mode="json"), db.order, db.priorities, db.plan["result"]], sort_keys=True)


def reference(monkeypatch) -> tuple[Counter, str, int]:
    """One job with nothing going wrong: (questions asked, the finished plan, number of steps saved along the way)."""
    db, model = make(monkeypatch)
    db.run()
    assert db.job["status"] == "done", db.job
    return asked(model), shape(db), _saves(db) - 2         # less the first write (which planner) and the one in the final transaction


def _saves(db: FakeDB) -> int:
    return sum(name in ("save_learner_profile", "save_market_snapshot", "merge_plan") for name, _ in db.writes)


# ---------- a plain run ----------

def test_one_job_runs_every_step_once_and_saves_a_finished_plan(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    assert db.job["status"] == "done" and db.status == "ready" and db.job["error"] is None
    calls = Counter(r["step"] for r in model.requests)
    assert {s: calls[s] for s in ("profile", "market", "areas", "topics", "course", "links")} == {
        "profile": 1, "market": 1, "areas": 1, "topics": len(AREAS), "course": len(AREAS), "links": 1}
    assert calls["merge"] > 1 and calls["priority"] > 1 and calls["details"] > 1 and calls["outline"] == calls["old_details"] == 0
    assert set(calls) == set(STEPS)
    assert set(asked(model).values()) == {1}

    graph = db.graph
    assert len(graph.modules) == len(AREAS) and len(db.order) == len(graph.concepts) == len(db.priorities)
    position = {slug: n for n, slug in enumerate(db.order)}
    assert all(position[e.source] < position[e.target] for e in graph.edges)          # nothing before what it needs
    must = [slug for slug, (priority, _rank) in db.priorities.items() if priority == "must"]
    assert 0 < len(must) <= 0.4 * len(graph.concepts)
    assert all(db.priorities[e.source][0] in ("must", "good") for e in graph.edges if db.priorities[e.target][0] == "must")
    record = db.plan["result"]
    assert record["source"] == "model only" and record["basic"] is True
    assert record["areas_model"] == gateway.load_models()["gemini"]["strong"]
    assert record["planned_minutes"] <= 80 * 60 and record["complete_map"]
    assert db.job["counts"]["concepts"] == len(graph.concepts) and db.job["counts"]["modules_done"] == len(AREAS)
    assert db.job["counts"]["llm_calls"] == len(model.requests)


def test_several_topics_on_the_form_are_planned_as_one_subject(monkeypatch):
    db, model = make(monkeypatch, intake=Intake(topics=["Wheels", "Brakes"]))
    db.run()
    assert db.job["status"] == "done"
    assert len(model.calls("areas")) == 1 and "subject: Wheels, Brakes\n" in model.calls("areas")[0]["user"]


def test_the_form_answers_the_profiler_and_the_time_to_the_date(monkeypatch):
    db, model = make(monkeypatch, intake=Intake(topics=["Brakes"], deadline_days=70, weekly_hours=6))
    db.run()
    sent = model.calls("profile")[0]
    assert "<time_budget>60 hours</time_budget>" in sent["user"] and "You describe a learner for StudyGraph" in sent["system"]


def test_the_planner_has_thirty_minutes(monkeypatch):
    import asyncio
    seen, real = [], asyncio.timeout
    monkeypatch.setattr(runner.asyncio, "timeout", lambda s: seen.append(s) or real(s))
    db, _ = make(monkeypatch)
    db.run()
    assert seen == [1800]


def test_a_busy_strong_model_is_tried_once_and_the_light_one_writes_the_areas(monkeypatch):
    db, model = make(monkeypatch)
    strong, cheap = gateway.load_models()["gemini"]["strong"], gateway.load_models()["gemini"]["cheap"]
    model.script = lambda step, _user: "unavailable" if step == "areas" and model.requests[-1:] and len(model.calls("areas")) == 0 else None
    db.run()
    assert db.job["status"] == "done"
    assert [(r["model"], r["ok"], r["timeout"]) for r in model.calls("areas")] == [(strong, False, 90), (cheap, True, 120)]
    assert db.plan["result"]["areas_model"] == cheap


def test_a_rejected_key_asks_for_a_new_one(monkeypatch):
    db, model = make(monkeypatch)
    model.script = lambda step, _user: "auth" if step == "areas" else None
    db.run()
    assert db.job["status"] == "needs_key" and len(model.calls("areas")) == 1
    assert "'the areas'" in db.job["error"]


# ---------- the second list ----------

def test_the_second_list_of_an_area_is_asked_without_showing_it_the_plan(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    written = [f"The {word} of a bicycle" for name, _ in AREAS for word in model.words[name]]
    lines = dict(AREAS)
    asked_about = []
    for request in model.calls("course"):
        name = request["user"].split("<area>\n")[1].split("\n")[0]
        asked_about.append(name)
        assert not any(topic in request["user"] for topic in written)
        assert lines[name] not in request["user"]                        # not even this area's own description
        assert all(line in request["user"] for other, line in AREAS if other != name)
    assert sorted(asked_about) == sorted(lines)
    topics = [t for area in db.plan["result"]["complete_map"] for t in area["topics"]]
    added = {t["name"] for t in topics if t["from_second"]}
    assert added == {f"{start} {model.words[name][0]}" for name, _ in AREAS for start in ("Parts around the", "Choosing a")}
    assert len(topics) == len(written) + len(added) - 1          # the reordered names were not added again; the fake merge removes one pair
    assert db.job["counts"]["concepts"] == len(topics)


def test_every_topic_is_compared_and_the_merge_takes_as_many_requests_as_the_plan_needs(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    pairs = db.plan["merge.pairs"]["pairs"]
    topics = len(db.graph.concepts) + 1
    assert {i for p in pairs for i in (p["first"], p["second"])} == {f"t{n:03d}" for n in range(1, topics + 1)}
    assert len(model.calls("merge")) == -(-len(pairs) // 10) > 1


@pytest.mark.parametrize("provider,writer_tier", [("gemini", "cheap"), ("anthropic", "strong"), ("openai", "strong")])
def test_each_step_uses_its_model_and_thinks_only_where_it_should(monkeypatch, provider, writer_tier):
    db, model = make(monkeypatch)
    db.run(provider=provider)
    assert db.job["status"] == "done", db.job
    models = gateway.load_models()[provider]
    for step, tier, thinking in [("topics", writer_tier, "medium"), ("course", writer_tier, "medium"), ("merge", "cheap", "medium"),
                                 ("priority", "cheap", None), ("links", "cheap", None), ("areas", "strong", None)]:
        assert {(r["model"], r["thinking"]) for r in model.calls(step)} == {(models[tier], thinking)}, step
    assert db.plan["result"]["basic"] is (writer_tier == "cheap")


# ---------- stop after every saved step, then retry ----------

def test_a_stop_after_any_step_then_a_retry_asks_nothing_twice(monkeypatch):
    questions, finished, saves = reference(monkeypatch)
    assert saves >= len(AREAS) + 8
    for stop_after in range(saves + 1):                    # 0 = right after the first write, before any question
        db, model = make(monkeypatch)
        db.stop = lambda d, n=stop_after: _saves(d) - 1 >= n
        if stop_after == 0:
            with pytest.raises(Stop):                      # that write happens before the job's error handling, as the status write does
                db.run()
        else:
            db.run()
        if stop_after:
            assert db.job["status"] == "failed" and db.status == "failed", stop_after
        assert "result" not in db.plan and db.graph is None, stop_after                  # never a finished plan
        db.run(resume=True)
        assert db.job["status"] == "done" and db.status == "ready", (stop_after, db.job)
        assert asked(model) == questions, stop_after                                    # each question answered exactly once
        assert shape(db) == finished, stop_after


def test_a_failure_at_any_request_then_a_retry_asks_only_what_was_missing(monkeypatch):
    questions, finished, _ = reference(monkeypatch)
    assert {step for step, _ in questions} == set(STEPS)
    for target in questions:
        db, model = make(monkeypatch)
        model.script = lambda step, user, t=target: "quota_exhausted" if (step, user) == t else None
        db.run()
        assert db.job["status"] == "failed" and db.status == "failed" and "result" not in db.plan, target[0]
        assert db.job["error"].startswith("quota_exhausted: "), target[0]
        first_run = asked(model)
        assert target not in first_run and set(first_run.values()) <= {1}, target[0]
        model.script = lambda _step, _user: None
        db.run(resume=True)
        assert db.job["status"] == "done", (target[0], db.job)
        assert asked(model) == questions and shape(db) == finished, target[0]


def test_running_out_of_time_keeps_the_steps_and_the_retry_goes_on(monkeypatch):
    import asyncio
    questions, finished, _ = reference(monkeypatch)
    db, model = make(monkeypatch)
    plain = model.request

    async def slow_gap(**kwargs):
        if '"title":"CourseList"' in kwargs["messages"][0]["content"]:
            await asyncio.sleep(30)
        return await plain(**kwargs)
    monkeypatch.setattr(gateway, "_request", slow_gap)
    db.run(deadline_seconds=1)
    assert db.job["error"].startswith("deadline: ") and "Retry continues" in db.job["error"] and db.status == "failed"
    monkeypatch.setattr(gateway, "_request", plain)
    db.run(resume=True)
    assert db.job["status"] == "done" and asked(model) == questions and shape(db) == finished


def test_a_busy_provider_gets_one_more_try_for_that_area_alone(monkeypatch):
    db, model = make(monkeypatch)
    model.script = lambda step, user: ("unavailable" if step == "topics" and "<area>\nBrakes:" in user
                                       and sum("<area>\nBrakes:" in r["user"] for r in model.calls("topics")) < 5 else None)
    db.run()                                                    # 1 request + 4 waits fail, then the try alone succeeds
    assert db.job["status"] == "done"
    assert sum("<area>\nBrakes:" in r["user"] for r in model.calls("topics")) == 6


# ---------- wrong and cut-off answers ----------

def _first_question(questions: Counter, step: str) -> tuple[str, str]:
    return next(q for q in questions if q[0] == step)


@pytest.mark.parametrize("how", ["wrong", "cut"])
@pytest.mark.parametrize("step", STEPS)
def test_one_bad_answer_at_any_step_is_asked_again(monkeypatch, step, how):
    questions, finished, _ = reference(monkeypatch)
    target = _first_question(questions, step)
    db, model = make(monkeypatch)
    done: list[int] = []

    def once(s, user):
        if (s, user) == target and not done:
            done.append(1)
            return how
        return None
    model.script = once
    db.run()
    assert done and db.job["status"] == "done", db.job
    if step != "areas":                  # at the areas the bad answer is the strong model's one try, so the light model writes them instead
        assert shape(db) == finished


@pytest.mark.parametrize("how,requests", [("wrong", 2 * ATTEMPTS), ("cut", ATTEMPTS)])
@pytest.mark.parametrize("step", STEPS)
def test_a_step_that_stays_bad_fails_by_name_within_the_limit(monkeypatch, step, how, requests):
    questions, finished, _ = reference(monkeypatch)
    target = _first_question(questions, step)
    db, model = make(monkeypatch)

    def always(s, user):
        return how if s == step and user.startswith(target[1]) else None      # a repair sends the same question again
    model.script = always
    db.run()
    bad = [r for r in model.requests if not r["ok"]]
    if step == "areas":                                            # plus the strong model's one try (with its repair)
        requests += 2 if how == "wrong" else 1
    assert len(bad) == requests, [r["step"] for r in bad]
    assert db.job["status"] == "failed" and db.status == "failed" and "result" not in db.plan
    kind = "bad_output" if how == "wrong" else "truncated"
    assert db.job["error"].startswith(f"{kind}: Planning stopped at the step '")
    if step == "details":
        assert db.graph is None and db.partial is not None and "Finished work was kept" in db.job["error"]
    else:
        assert db.graph is None and db.partial is None
    model.script = lambda _step, _user: None
    db.run(resume=True)
    assert db.job["status"] == "done"
    assert set(asked(model).values()) == {1}
    if step != "areas":
        assert asked(model) == questions and shape(db) == finished


# ---------- never half-finished ----------

def test_if_the_final_save_fails_nothing_of_it_is_kept_and_a_retry_saves_without_asking_the_model(monkeypatch):
    db, model = make(monkeypatch)
    db.fail_write = "set_concept_priority"
    db.run()
    assert db.job["status"] == "failed" and db.status == "failed"
    assert db.graph is None and "result" not in db.plan and db.priorities == {}
    before = len(model.requests)
    db.fail_write = None
    db.run(resume=True)
    assert db.job["status"] == "done" and db.status == "ready" and len(model.requests) == before


def test_a_partly_written_plan_keeps_its_order_and_priorities_but_is_failed(monkeypatch):
    db, model = make(monkeypatch)
    model.script = lambda step, user: "quota_exhausted" if step == "details" and "<module>brakes:" in user else None
    db.run()
    assert db.status == "failed" and db.partial is not None and db.graph is None
    outline = db.partial.outline
    assert db.order == [c.slug for c in outline.concepts] and set(db.priorities) == set(db.order)
    assert 0 < len(db.partial.details) < len(outline.concepts)


# ---------- which planner a retry uses ----------

def test_a_retry_keeps_the_planner_that_started_even_after_the_switch_is_turned_off(monkeypatch):
    db, model = make(monkeypatch)
    model.script = lambda step, _user: "quota_exhausted" if step == "course" else None
    db.run()
    model.script = lambda _step, _user: None
    db.install(monkeypatch, model, new_planner=False)
    db.run(resume=True)
    assert db.job["status"] == "done" and db.plan["result"]["source"] == "model only"
    assert not model.calls("outline")


def test_a_roadmap_started_by_the_single_reply_planner_is_retried_by_it(monkeypatch):
    db, model = make(monkeypatch, new_planner=False)
    model.script = lambda step, user: "quota_exhausted" if step == "old_details" and "<module>m2:" in user else None
    db.run()
    model.script = lambda _step, _user: None
    db.install(monkeypatch, model, new_planner=True)
    db.run(resume=True)
    assert db.job["status"] == "done" and db.plan == {}
    assert not model.calls("areas") and len(model.calls("outline")) == 1


def test_a_job_that_failed_on_its_first_question_is_still_retried_by_the_area_planner(monkeypatch):
    db, model = make(monkeypatch)
    model.script = lambda step, _user: "quota_exhausted" if step == "profile" else None
    db.run()
    assert db.plan == {"planner": "areas"} and "'your learner profile'" in db.job["error"]
    model.script = lambda _step, _user: None
    db.install(monkeypatch, model, new_planner=False)
    db.run(resume=True)
    assert db.job["status"] == "done" and model.calls("areas") and not model.calls("outline")


@pytest.mark.parametrize("new_planner,prompt", [(False, "profiler_questions"), (True, "questions")])
def test_the_follow_up_questions_use_the_prompt_of_the_planner_that_is_on(monkeypatch, new_planner, prompt):
    model = FakeModel()
    monkeypatch.setattr(gateway, "_request", model.request)
    monkeypatch.setattr(roadmaps, "get_settings", lambda: SimpleNamespace(new_planner=new_planner))
    asyncio.run(roadmaps.profile_questions(Intake(topics=["Bicycle repair"]), x_llm_key="test-key", x_llm_provider="gemini", _user_id="u"))
    expected = system_prompt("questions") if new_planner else load_prompt("profiler_questions")
    assert [r["system"].startswith(expected) for r in model.requests] == [True], prompt
