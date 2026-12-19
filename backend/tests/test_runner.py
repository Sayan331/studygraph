"""
test_runner.py - the background job's stages, failures and deadline, all faked (no network, no database).

The agents and the repo functions are replaced by recorders, so the test shows the order of stages,
what is written to the job row, and that finished work is kept when the job stops early.
"""
import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

from app.agents.architect import ArchitectProgress, PartialGraphError
from app.llm.gateway import LLMError, LLMResult, resolve_model
from app.pipeline import runner
from app.schemas.graph import Concept, ConceptDetail, ConceptGraph, ConceptOutline, Module, OutlineConcept
from app.schemas.profile import Intake

SECRET = "sk-super-secret-key"


def _call(model="m", finish="stop", fallback=False):
    return LLMResult(text="", model=model, tokens_in=1, tokens_out=10, seconds=0.1,
                     finish_reason=finish, reasoning_tokens=3, fallback_used=fallback)


def _outline():
    return ConceptOutline(
        modules=[Module(slug="m1", title="One"), Module(slug="m2", title="Two")],
        concepts=[OutlineConcept(slug=s, title=s, module=m, level="core", summary="x", est_minutes=30)
                  for s, m in (("a", "m1"), ("b", "m2"))],
    )


def _graph():
    cs = [Concept(slug=s, title=s, module=m, level="core", description="d", why_it_matters="w",
                  relates_to_summary="r", est_minutes=30, market_weight=0.5) for s, m in (("a", "m1"), ("b", "m2"))]
    return ConceptGraph(modules=_outline().modules, concepts=cs, edges=[])


class Result:
    def __init__(self, value, calls):
        self.value, self.calls = value, calls


@pytest.fixture
def world(monkeypatch):
    """Fake agents + fake repo. `w.log` lists every repo call in order; `w.arch` decides what the architect does."""
    w = type("W", (), {})()
    w.log, w.arch, w.keys_seen = [], None, []

    @asynccontextmanager
    async def fake_session():
        class S:
            @asynccontextmanager
            async def begin(self_inner):
                yield
        yield S()

    def recorder(name):
        async def fn(_session, *args, **kwargs):
            w.log.append((name, args, kwargs))
        return fn

    for name in ("update_job", "save_learner_profile", "save_market_snapshot", "save_graph", "save_partial", "set_roadmap_status"):
        monkeypatch.setattr(runner.repo, name, recorder(name))

    async def fake_profile(intake, answers, *, provider, api_key):
        w.keys_seen.append(api_key)
        return Result("PROFILE", [_call("cheap")])

    async def fake_market(domain, role, *, provider, api_key):
        w.keys_seen.append(api_key)
        return Result("MARKET", [_call("cheap")])

    async def fake_build_graph(intake, profile, market, *, provider, api_key, on_progress, checkpoint, **_):
        w.keys_seen.append(api_key)
        await checkpoint(ArchitectProgress(outline=_outline()))
        return await w.arch(checkpoint)

    async def ok_arch(checkpoint):
        await checkpoint(ArchitectProgress(outline=_outline(), details={"a": _detail("a")}))
        return Result(_graph(), [_call(resolve_model("gemini", "strong")), _call("cheap", finish="length", fallback=True)])

    w.arch = ok_arch
    monkeypatch.setattr(runner.profiler, "build_profile", fake_profile)
    monkeypatch.setattr(runner.market_analyst, "analyse", fake_market)
    monkeypatch.setattr(runner.architect, "build_graph", fake_build_graph)
    monkeypatch.setattr(runner.architect, "study_order", lambda g: ["a", "b"])
    w.factory = fake_session

    def run(**extra):
        asyncio.run(runner.run_generate_job(
            job_id=uuid4(), roadmap_id=uuid4(), user_id="u", intake=Intake(topics=["RAG"]), provider="gemini",
            api_key=SECRET, session_factory=fake_session, **extra))
    w.run = run
    return w


def _detail(slug):
    return ConceptDetail(slug=slug, description="d", why_it_matters="w", relates_to_summary="r")


def _job_updates(w):
    return [kw for name, _a, kw in w.log if name == "update_job"]


def test_happy_path_stages_and_final_counts(world):
    world.run()
    updates = _job_updates(world)
    assert [u["stage"] for u in updates if "stage" in u] == ["profiler", "market_analyst", "architect", "saving", "done"]
    assert updates[0]["status"] == "running"
    final = updates[-1]
    assert final["status"] == "done" and final["error"] is None
    c = final["counts"]
    assert (c["llm_calls"], c["strong_calls"], c["cheap_calls"], c["fallback_calls"], c["cut_off_calls"]) == (4, 1, 3, 1, 1)
    assert [n for n, *_ in world.log if n.startswith("save") or n == "set_roadmap_status"] == [
        "save_learner_profile", "save_market_snapshot", "save_graph", "set_roadmap_status"]
    assert world.log[-2][0] == "set_roadmap_status" and world.log[-2][1][1] == "ready"


def test_checkpoints_report_modules_done(world):
    world.run()
    counts = [u["counts"] for u in _job_updates(world) if "counts" in u and "modules_done" in u["counts"] and u["counts"].get("llm_calls") is None]
    assert counts == [{"concepts": 2, "modules": 2, "modules_done": 0}, {"concepts": 2, "modules": 2, "modules_done": 1}]


def test_provider_error_marks_job_failed_with_kind(world):
    async def boom(checkpoint):
        raise LLMError("The model did not answer within 240s.", "timeout")
    world.arch = boom
    world.run()
    last = _job_updates(world)[-1]
    assert last["status"] == "failed" and last["error"].startswith("timeout: The model did not answer")
    assert "Finished work was kept: 0 of 2" in last["error"]            # the outline was kept
    assert ("save_partial" in [n for n, *_ in world.log]) and "save_graph" not in [n for n, *_ in world.log]
    assert world.log[-1][0] == "set_roadmap_status" and world.log[-1][1][1] == "failed"


def test_bad_key_needs_key_status(world):
    async def bad(checkpoint):
        raise LLMError("The provider rejected this API key.", "auth")
    world.arch = bad
    world.run()
    assert _job_updates(world)[-1]["status"] == "needs_key"


def test_partial_graph_error_keeps_its_progress(world):
    progress = ArchitectProgress(outline=_outline(), details={"a": _detail("a")})

    async def partial(checkpoint):
        raise PartialGraphError("Details are missing for 1 of 2 modules (Two).", "unavailable", progress, ["Two"])
    world.arch = partial
    world.run()
    saved = [a for n, a, _ in world.log if n == "save_partial"]
    assert saved and saved[0][1].details.keys() == {"a"}
    assert "1 of 2 concepts have details" in _job_updates(world)[-1]["error"]


def test_deadline_stops_the_job_and_keeps_finished_work(world):
    async def hangs(checkpoint):
        await checkpoint(ArchitectProgress(outline=_outline(), details={"a": _detail("a")}))
        await asyncio.sleep(30)
    world.arch = hangs
    world.run(deadline_seconds=0.2)
    last = _job_updates(world)[-1]
    assert last["status"] == "failed" and last["error"].startswith("deadline: ")
    assert "stopped" in last["error"] and "1 of 2 concepts have details" in last["error"]
    assert "save_partial" in [n for n, *_ in world.log]


def test_unexpected_bug_is_reported_by_type_only(world):
    async def bug(checkpoint):
        raise ValueError(f"leaked {SECRET}")
    world.arch = bug
    world.run()
    err = _job_updates(world)[-1]["error"]
    assert err == "internal: Unexpected error (ValueError)." and SECRET not in repr(world.log)


def test_key_goes_to_the_agents_but_never_into_a_write(world):
    world.run()
    assert world.keys_seen == [SECRET] * 3
    assert SECRET not in repr(world.log)
