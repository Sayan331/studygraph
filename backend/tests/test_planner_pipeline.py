import asyncio
import json
from collections import Counter
from types import SimpleNamespace

import pytest

from app.agents import area_planner
from app.agents.planner_prompts import system_prompt
from app.api import roadmaps
from app.llm import gateway
from app.settings import get_settings
from app.llm.prompts import load_prompt
from app.limits import get_limits
from app.pipeline import runner
from app.schemas.profile import Intake
from tests.fakes_planner import AREAS, CASES, STARTER, UNCLAIMED, FakeDB, FakeModel, Stop

ATTEMPTS = 2
STEPS = ["profile", "market", "areas", "topics", "course", "links", "editor", "priority", "same", "details"]
STRONG_STEPS = ("areas", "editor")
SUBJECT = [name for name, _line, kind in AREAS if kind == "subject"]


@pytest.fixture(autouse=True)
def small_requests(monkeypatch):
    """Small batches, so that ranking and the module text each take several requests and can be stopped between them."""
    limits = get_limits()
    planner = limits.planner.model_copy(update={"priority_groups_per_call": 6, "details_batch": 5})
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
    return asked(model), shape(db), _saves(db) - 2


def _saves(db: FakeDB) -> int:
    return sum(name in ("save_learner_profile", "save_market_snapshot", "merge_plan") for name, _ in db.writes)



def test_one_job_runs_every_step_once_and_saves_a_finished_plan(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    assert db.job["status"] == "done" and db.status == "ready" and db.job["error"] is None
    calls = Counter(r["step"] for r in model.requests)
    assert {s: calls[s] for s in ("profile", "market", "areas", "topics", "course", "links", "editor")} == {
        "profile": 1, "market": 1, "areas": 1, "topics": len(AREAS), "course": len(SUBJECT), "links": 1, "editor": 1}
    assert calls["priority"] > 1 and calls["details"] > 1 and calls["outline"] == calls["old_details"] == 0
    assert set(calls) == set(STEPS)
    assert set(asked(model).values()) == {1}

    graph = db.graph
    assert len(graph.modules) == len(AREAS) and len(db.order) == len(graph.concepts) == len(db.priorities)
    position = {slug: n for n, slug in enumerate(db.order)}
    assert all(position[e.source] < position[e.target] for e in graph.edges)
    must = [slug for slug, (priority, _rank) in db.priorities.items() if priority == "must"]
    assert 0 < len(must) <= 0.4 * len(graph.concepts)
    assert all(db.priorities[e.source][0] in ("must", "good") for e in graph.edges if db.priorities[e.target][0] == "must")
    record = db.plan["result"]
    assert record["source"] == "model only" and record["basic"] is False
    strong = gateway.load_models()["gemini"]["strong"]
    assert record["areas_model"] == record["editor_model"] == strong and record["fallbacks"] == {}
    assert set(record["models"]) == ({"areas", "links", "editor", "same_lesson"} | {k for k in db.plan if k.startswith(("topics.", "second.", "priority.", "detail."))})
    assert record["planned_minutes"] <= 80 * 60 and record["complete_map"]
    assert db.job["counts"]["concepts"] == len(graph.concepts) and db.job["counts"]["modules_done"] == len(AREAS)
    assert db.job["counts"]["llm_calls"] == len(model.requests)


def test_a_starter_area_is_short_first_never_must_know_and_gets_no_second_list(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    starter = db.plan["result"]["complete_map"][0]
    assert (starter["name"], starter["kind"], starter["covers"]) == (STARTER, "starter", [])
    assert len(starter["topics"]) == 5 and {t["level"] for t in starter["topics"]} == {"foundation"}
    assert not any(t["must_know"] for t in starter["topics"])
    second = {r["user"].split("<area>\n")[1].split("\n")[0] for r in model.calls("course")}
    assert second == set(SUBJECT) and CASES not in second
    prompts = {r["user"].split("<area>\n")[1].split(":")[0]: r["system"] for r in model.calls("topics")}
    assert all(("is the starter area of the plan" in text) == (name == STARTER) for name, text in prompts.items())


def test_a_beginner_gets_the_beginner_prompts_and_more_starter_topics(monkeypatch):
    db, model = make(monkeypatch, intake=Intake(topics=["Bicycle repair"], background="I have never held a tool."))
    model.profile = model.profile | {"levels": [{"domain": "Using hand tools", "level": "none", "reason": "Says they never held one."}]}
    db.run()
    assert "The learner says that they are a beginner" in model.calls("areas")[0]["system"]
    assert "start: Using hand tools: none\n" in model.calls("areas")[0]["user"]
    assert any("is a starter area of the plan" in r["system"] for r in model.calls("topics"))
    assert len(db.plan["result"]["complete_map"][0]["topics"]) == 7


def test_a_blank_form_tells_the_planner_no_level_at_all(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    assert all("start: the usual background for this subject (the form says nothing about it)\n" in r["user"]
               for step in ("areas", "topics", "course", "editor", "priority") for r in model.calls(step))
    assert "The learner has the usual background." in model.calls("areas")[0]["system"]


def test_every_standard_part_has_an_area_and_a_topic_or_is_reported_missing(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    report = db.plan["result"]["headings"]
    numbered = [h["heading"] for h in model.area_list()["course"]]
    assert [p["heading"] for p in report["parts"]] == numbered and all(p["area"] in SUBJECT for p in report["parts"])
    missing = {m["heading"] for m in report["missing"]}
    assert all(p["topics"] or p["heading"] in missing for p in report["parts"])
    assert missing == {UNCLAIMED}
    homeless = next(p for p in report["parts"] if p["heading"] == UNCLAIMED)
    listed = next(r["user"] for r in model.calls("topics") if f"<area>\n{homeless['area']}:" in r["user"])
    assert f"- {UNCLAIMED}" in listed.split("<headings>\n")[1]
    assert UNCLAIMED in model.calls("editor")[0]["user"]


def test_the_editors_changes_are_in_the_plan_and_in_its_record(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    edit = db.plan["result"]["editor"]
    assert len(edit["repeats"]) == len(SUBJECT) and len(edit["off_subject"]) == len(edit["added"]) == len(edit["unlinked"]) == 1
    names = [t["name"] for area in db.plan["result"]["complete_map"] for t in area["topics"]]
    assert "Fitting a bicycle lamp" in names and not any(n.endswith(" again") or "squeal" in n for n in names)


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


def _strong_and_light() -> tuple[str, str]:
    models = gateway.load_models()["gemini"]
    return models["strong"], models["cheap"]


def _script(model: FakeModel, step: str, outcomes: list, backup_outcomes: list):
    """The strong model and its backup get the given outcomes for `step`; everything else answers normally."""
    strong, _cheap = _strong_and_light()
    backup = gateway.GEMINI_HELIUM_BACKUP
    real = model.request

    async def request(**kwargs):
        title = json.loads(kwargs["messages"][0]["content"].split("It must match this JSON Schema:\n")[1])["title"]
        wanted = {"areas": "AreaList", "editor": "Editor"}[step]
        def script(_s, _u):
            if title != wanted:
                return None
            if kwargs["model"] == strong and outcomes:
                return outcomes.pop(0)
            if kwargs["model"] == backup and backup_outcomes:
                return backup_outcomes.pop(0)
            return None
        model.script = script
        return await real(**kwargs)
    return request


@pytest.mark.parametrize("step", STRONG_STEPS)
@pytest.mark.parametrize("outcomes,strong_requests,fell_back,backup_outcomes,uses_backup", [
    (["unavailable"] * 2, 3, None, [], False),
    (["unavailable"] * 4, 4, "unavailable", ["unavailable"], True),
    (["unavailable", "rate_limit", "connection", "unavailable"], 4, "unavailable", ["unavailable"], True),
    (["timeout"], 1, "timeout", [], False),
    (["quota_exhausted"], 1, "quota_exhausted", ["quota_exhausted"], True),
    (["wrong"], 2, None, [], False),
    (["wrong", "wrong"], 2, "bad_output", [], False),
    (["cut"], 1, "truncated", [], False),
    (["unavailable"] * 3 + ["wrong", "unavailable"], 5, "unavailable", ["unavailable"], True),
])
def test_a_strong_step_tries_only_so_often_and_then_the_light_model_answers(monkeypatch, caplog, step, outcomes, strong_requests,
                                                                             fell_back, backup_outcomes, uses_backup, helium):
    db, model = make(monkeypatch)
    strong, cheap = _strong_and_light()
    monkeypatch.setattr(gateway, "_request", _script(model, step, list(outcomes), list(backup_outcomes)))
    caplog.set_level("INFO", logger="studygraph.planner")
    db.run()
    assert db.job["status"] == "done", db.job
    used = [r for r in model.calls(step) if r["model"] == strong]
    assert len(used) == strong_requests
    assert {(r["thinking"], r["timeout"]) for r in used} == {("medium", 240)}
    expected_models = [strong] * strong_requests
    if uses_backup:
        expected_models.append(gateway.GEMINI_HELIUM_BACKUP)
    if fell_back:
        expected_models.append(cheap)
    assert [r["model"] for r in model.calls(step)] == expected_models
    light = [r for r in model.calls(step) if r["model"] == cheap]
    assert len(light) == (1 if fell_back else 0) and all(r["thinking"] == "medium" for r in light)
    record = db.plan["result"]
    assert record["fallbacks"] == ({step: fell_back} if fell_back else {})
    assert record["basic"] is bool(fell_back)
    assert db.plan[step]["basic"] is bool(fell_back)
    assert record[f"{step}_model"] == (cheap if fell_back else strong)
    warned = [m for m in caplog.messages if f"planner step {step}: FELL BACK to {cheap}" in m]
    assert len(warned) == (1 if fell_back else 0)
    assert bool(f"planner step {step}: answered by {strong}" in caplog.messages) == (fell_back is None)


@pytest.mark.parametrize("step", STRONG_STEPS)
def test_a_plan_whose_areas_or_editor_came_from_the_light_model_is_labelled_basic(monkeypatch, step):
    db, model = make(monkeypatch)
    strong = gateway.load_models()["anthropic"]["strong"]
    real = model.request
    title = {"areas": "AreaList", "editor": "Editor"}[step]

    async def request(**kwargs):
        wanted = kwargs["model"] == strong and f'"title":"{title}"' in kwargs["messages"][0]["content"]
        model.script = lambda _s, _u: "timeout" if wanted else None
        return await real(**kwargs)
    monkeypatch.setattr(gateway, "_request", request)
    db.run(provider="anthropic")
    assert db.job["status"] == "done", db.job
    assert db.plan["result"]["fallbacks"] == {step: "timeout"} and db.plan["result"]["basic"] is True


@pytest.mark.parametrize("step", STRONG_STEPS)
def test_a_rejected_key_at_a_strong_step_asks_for_a_new_one(monkeypatch, step, helium):
    db, model = make(monkeypatch)
    model.script = lambda s, _user: "auth" if s == step else None
    db.run()
    assert db.job["status"] == "needs_key" and len(model.calls(step)) == 1


def test_every_step_logs_the_model_that_answered_also_when_it_is_reused(monkeypatch, caplog):
    db, model = make(monkeypatch)
    model.script = lambda step, _user: "quota_exhausted" if step == "priority" else None
    caplog.set_level("INFO")
    db.run()
    model.script = lambda _step, _user: None
    caplog.clear()
    db.run(resume=True)
    assert db.job["status"] == "done"
    reused = [m for m in caplog.messages if m.startswith("planner step ") and m.endswith("(saved earlier, reused)")]
    assert {"areas", "links", "editor"} <= {m.split("planner step ")[1].split(":")[0] for m in reused}
    assert sum(m.startswith("planner step topics.") for m in reused) == len(AREAS)
    caplog.clear()
    fresh, _ = make(monkeypatch)
    fresh.run()
    said = " | ".join(caplog.messages)
    for key in fresh.plan["result"]["models"]:
        if not key.startswith("detail."):
            assert f"planner step {key}: answered by " in said, key
    assert "planner step study text of " in said and "planner step learner profile: answered by " in said
    assert "planner step interview topics: answered by " in said



def test_the_second_list_of_an_area_is_asked_without_showing_it_the_plan(monkeypatch):
    db, model = make(monkeypatch)
    db.run()
    written = [f"The {word} of a bicycle" for name, _line, _kind in AREAS for word in model.words[name]]
    lines = {name: line for name, line, _kind in AREAS}
    asked_about = []
    for request in model.calls("course"):
        name = request["user"].split("<area>\n")[1].split("\n")[0]
        asked_about.append(name)
        assert not any(topic in request["user"] for topic in written)
        assert lines[name] not in request["user"]
        assert all(line in request["user"] for other, line in lines.items() if other != name)
    assert sorted(asked_about) == sorted(SUBJECT)
    topics = [t for area in db.plan["result"]["complete_map"] for t in area["topics"]]
    assert {t["name"] for t in topics if t["from_second"]} == {f"{start} {model.words[name][0]}" for name in SUBJECT
                                                             for start in ("Parts around the", "Choosing a")}


@pytest.mark.parametrize("provider,writer_tier", [("gemini", "cheap"), ("anthropic", "strong"), ("openai", "strong")])
def test_each_step_uses_its_model_and_thinks_only_where_it_should(monkeypatch, provider, writer_tier):
    db, model = make(monkeypatch)
    db.run(provider=provider)
    assert db.job["status"] == "done", db.job
    models = gateway.load_models()[provider]
    for step, tier, thinking in [("topics", writer_tier, "medium"), ("course", writer_tier, "medium"), ("editor", "strong", "medium"),
                                 ("priority", "cheap", None), ("links", "cheap", None), ("areas", "strong", "medium")]:
        assert {(r["model"], r["thinking"]) for r in model.calls(step)} == {(models[tier], thinking)}, step
    assert db.plan["result"]["basic"] is False


def test_gemini_defaults_with_the_new_planner_use_only_the_light_path(monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "new_planner", True)
    db, model = make(monkeypatch)
    caplog.set_level("INFO", logger="studygraph.planner")
    db.run()
    assert db.job["status"] == "done" and db.plan["result"]["basic"] is False
    assert db.plan["result"]["fallbacks"] == {}
    for step in STRONG_STEPS:
        assert [(r["model"], r["timeout"], r["thinking"]) for r in model.calls(step)] == [
            ("gemini/gemini-3.5-flash-lite", 300, "medium")]
        assert "fell_back" not in db.plan[step] and db.plan[step]["basic"] is False
    assert not any("FELL BACK" in message for message in caplog.messages)


def test_a_light_strong_choice_is_not_basic_even_when_the_cheap_model_differs(monkeypatch):
    db, model = make(monkeypatch)
    chosen = "gemini/gemini-flash-lite-latest"
    token = gateway.llm_overrides.set(gateway.LLMOverrides(strong_model=chosen))
    try:
        db.run()
    finally:
        gateway.llm_overrides.reset(token)
    assert db.job["status"] == "done" and db.plan["result"]["basic"] is False
    for step in STRONG_STEPS:
        assert [r["model"] for r in model.calls(step)] == [chosen]
        assert db.plan[step]["basic"] is False
    writers = [value for key, value in db.plan.items() if key.startswith(("topics.", "second."))]
    assert writers and all(value["basic"] for value in writers)


def test_helium_on_both_tiers_still_uses_the_backup(monkeypatch):
    db, model = make(monkeypatch)
    model.script = lambda step, _user: "quota_exhausted" if step == "areas" and not model.calls(step) else None
    token = gateway.llm_overrides.set(gateway.LLMOverrides(strong_model=gateway.GEMINI_HELIUM, cheap_model=gateway.GEMINI_HELIUM))
    try:
        db.run()
    finally:
        gateway.llm_overrides.reset(token)
    assert db.job["status"] == "done" and db.plan["result"]["basic"] is False
    assert [r["model"] for r in model.calls("areas")] == [gateway.GEMINI_HELIUM, gateway.GEMINI_HELIUM_BACKUP]
    assert db.plan["result"]["fallbacks"] == {}


def test_a_strong_writer_answered_by_the_light_model_is_labelled_basic(monkeypatch):
    db, _model = make(monkeypatch)
    cheap = gateway.load_models()["anthropic"]["cheap"]
    real = area_planner.generate_structured
    replaced = False

    async def generate(schema, **kwargs):
        nonlocal replaced
        result = await real(schema, **kwargs)
        if not replaced and kwargs["tier"] == "strong" and schema.__name__ in {"TopicList", "StarterTopicList", "CourseList"}:
            result.calls[-1].model = cheap
            replaced = True
        return result

    monkeypatch.setattr(area_planner, "generate_structured", generate)
    db.run(provider="anthropic")
    writer_models = [model for key, model in db.plan["result"]["models"].items() if key.startswith(("topics.", "second."))]
    assert replaced and writer_models.count(cheap) == 1 and db.plan["result"]["basic"] is True



def test_a_stop_after_any_step_then_a_retry_asks_nothing_twice(monkeypatch):
    questions, finished, saves = reference(monkeypatch)
    assert saves >= len(AREAS) + len(SUBJECT) + 7
    for stop_after in range(saves + 1):
        db, model = make(monkeypatch)
        db.stop = lambda d, n=stop_after: _saves(d) - 1 >= n
        if stop_after == 0:
            with pytest.raises(Stop):
                db.run()
        else:
            db.run()
        if stop_after:
            assert db.job["status"] == "failed" and db.status == "failed", stop_after
        assert "result" not in db.plan and db.graph is None, stop_after
        db.run(resume=True)
        assert db.job["status"] == "done" and db.status == "ready", (stop_after, db.job)
        assert asked(model) == questions, stop_after
        assert shape(db) == finished, stop_after


def test_a_failure_at_any_request_then_a_retry_asks_only_what_was_missing(monkeypatch):
    questions, finished, _ = reference(monkeypatch)
    assert {step for step, _ in questions} == set(STEPS)
    for target in questions:
        db, model = make(monkeypatch)
        model.script = lambda step, user, t=target: "quota_exhausted" if (step, user) == t else None
        db.run()
        if target[0] == "same":                           # joining repeated topics may fail: the plan is finished without it
            assert db.job["status"] == "done" and db.plan["result"]["same_lesson"]["failed"] == "quota_exhausted"
            continue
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
    db.run()
    assert db.job["status"] == "done"
    assert sum("<area>\nBrakes:" in r["user"] for r in model.calls("topics")) == 6



def _first_question(questions: Counter, step: str) -> tuple[str, str]:
    return next(q for q in questions if q[0] == step)


@pytest.mark.parametrize("how", ["wrong", "cut"])
@pytest.mark.parametrize("step", STEPS)
def test_one_bad_answer_at_any_step_is_asked_again(monkeypatch, step, how, helium):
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
    if step not in STRONG_STEPS or how == "wrong":
        assert shape(db) == finished


@pytest.mark.parametrize("how,requests", [("wrong", 2 * ATTEMPTS), ("cut", ATTEMPTS)])
@pytest.mark.parametrize("step", STEPS)
def test_a_step_that_stays_bad_fails_by_name_within_the_limit(monkeypatch, step, how, requests, helium):
    questions, finished, _ = reference(monkeypatch)
    target = _first_question(questions, step)
    db, model = make(monkeypatch)

    def always(s, user):
        return how if s == step and user.startswith(target[1]) else None
    model.script = always
    db.run()
    bad = [r for r in model.requests if not r["ok"]]
    if step in STRONG_STEPS:
        requests += 2 if how == "wrong" else 1
    assert len(bad) == requests, [r["step"] for r in bad]
    kind = "bad_output" if how == "wrong" else "truncated"
    if step == "same":                                    # joining repeated topics may fail: the plan is finished without it
        assert db.job["status"] == "done" and db.plan["result"]["same_lesson"]["failed"] == kind
        return
    assert db.job["status"] == "failed" and db.status == "failed" and "result" not in db.plan
    assert db.job["error"].startswith(f"{kind}: Planning stopped at the step '")
    if step == "details":
        assert db.graph is None and db.partial is not None and "Finished work was kept" in db.job["error"]
    else:
        assert db.graph is None and db.partial is None
    model.script = lambda _step, _user: None
    db.run(resume=True)
    assert db.job["status"] == "done"
    assert set(asked(model).values()) == {1}
    if step not in STRONG_STEPS:
        assert asked(model) == questions and shape(db) == finished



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
