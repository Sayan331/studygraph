"""
test_long_planning.py - what the `new_planner` switch changes for the single-reply planner, when it retries a roadmap it had started: a
30-minute limit, module details saved as they arrive, and a waiting retry that hands back its place. With the switch off, planning behaves
as before. (New jobs with the switch on use the area-by-area planner: test_planner_pipeline.py.) No network, no database.
"""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import quota
from app.agents import architect
from app.agents.architect import ArchitectProgress
from app.db import quota_repo, repo
from app.db.repo import ResumeState
from app.llm import gateway
from app.pipeline import runner
from app.schemas.graph import ConceptOutline, Module, OutlineConcept
from app.schemas.profile import Intake
from app.settings import Settings
from tests.test_repo import QueueSession, Rows
from tests.test_runner import _detail, _graph, _job_updates, world  # noqa: F401  (`world` is a fixture)


def _settings(on: bool) -> Settings:
    return Settings(database_url="postgresql://x", supabase_url="http://x", new_planner=on, _env_file=None)


def test_the_switch_is_off_unless_asked_for():
    assert Settings.model_fields["new_planner"].default is False
    assert _settings(False).planning_deadline_seconds == 900
    assert _settings(True).planning_deadline_seconds == 1800


@pytest.mark.parametrize("on", [False, True])
def test_the_job_saves_module_details_and_frees_slots_only_with_the_switch_on(world, monkeypatch, on):
    seen = {}

    async def fake_save(_session, _roadmap_id, details):
        seen.setdefault("saved", []).append(sorted(details))

    async def fake_build_graph(*_a, checkpoint, free_slot_while_waiting, **_k):
        seen["free"] = free_slot_while_waiting
        outline = ConceptOutline(modules=_graph().modules, concepts=[
            OutlineConcept(slug=s, title=s, module=m, level="core", summary="x", est_minutes=30) for s, m in (("a", "m1"), ("b", "m2"))])
        await checkpoint(ArchitectProgress(outline=outline))                                   # the outline alone: no details yet
        await checkpoint(ArchitectProgress(outline=outline, details={"a": _detail("a")}))
        return SimpleNamespace(value=_graph(), calls=[])

    real_timeout = asyncio.timeout

    def spy_timeout(seconds):
        seen["deadline"] = seconds
        return real_timeout(seconds)

    monkeypatch.setattr(runner, "get_settings", lambda: _settings(on))
    monkeypatch.setattr(runner.repo, "save_details", fake_save)
    monkeypatch.setattr(runner.architect, "build_graph", fake_build_graph)
    monkeypatch.setattr(runner.asyncio, "timeout", spy_timeout)

    async def saved_by_the_single_reply_planner(_session, _roadmap_id, _user_id):
        return ResumeState(intake=Intake(topics=["RAG"]), profile="SAVED", progress=None)

    async def saved_snapshot(_session, _domain):
        return "MARKET"
    monkeypatch.setattr(runner.repo, "load_resume_state", saved_by_the_single_reply_planner)
    monkeypatch.setattr(runner.repo, "load_latest_market_snapshot", saved_snapshot)
    world.run(resume=True)
    assert _job_updates(world)[-1]["status"] == "done"
    assert seen["free"] is on
    assert seen["deadline"] == (1800 if on else 900)
    assert seen.get("saved") == ([["a"]] if on else None)


@pytest.mark.parametrize("free", [False, True])
def test_a_module_waiting_to_retry_lets_the_next_one_start(monkeypatch, free):
    """Two places, three modules, the first two hit an overload. With the switch on the third starts during their wait."""
    outline = ConceptOutline(
        modules=[Module(slug=f"m{i}", title=f"M{i}") for i in (1, 2, 3)],
        concepts=[OutlineConcept(slug=f"c{i}", title=f"c{i}", module=f"m{i}", level="core", summary="x", est_minutes=30) for i in (1, 2, 3)])
    order: list[str] = []
    failed: set[str] = set()

    async def fake_call(*, fallback=False, **call):
        name = call["model"]
        order.append(name)
        if name in ("m1", "m2") and name not in failed:
            failed.add(name)
            raise gateway.LLMError("overloaded", "unavailable")
        return SimpleNamespace()

    async def fake_details(module, _outline, _context, _settings):
        await gateway._call_with_retries(patience="background", model=module.slug)
        return {f"c{module.slug[1]}": _detail(f"c{module.slug[1]}")}, []

    real_sleep = asyncio.sleep

    async def short_sleep(_seconds):
        for _ in range(5):
            await real_sleep(0)

    monkeypatch.setattr(gateway, "_call_once", fake_call)
    monkeypatch.setattr(gateway.asyncio, "sleep", short_sleep)
    monkeypatch.setattr(architect, "_module_details", fake_details)
    monkeypatch.setattr(architect, "_context", lambda *_a: "")
    result = asyncio.run(architect.build_graph(None, None, None, provider="gemini", api_key="k", free_slot_while_waiting=free,
                                               resume=ArchitectProgress(outline=outline)))
    assert len(result.value.concepts) == 3
    assert order.index("m3") == (2 if free else 4)     # free: before any retry; otherwise only after both had retried


def test_a_job_cancelled_during_a_freed_wait_does_not_release_the_place_twice():
    async def scenario():
        gate = asyncio.Semaphore(1)

        async def waiting():
            async with gateway.RetrySlot(gate) as slot:
                await slot.sleep(60)

        task = asyncio.create_task(waiting())
        await asyncio.sleep(0.01)
        assert not gate.locked()                       # handed back while waiting
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await gate.acquire()
        return gate.locked()

    assert asyncio.run(scenario())                     # still exactly one place


def test_a_retry_reuses_details_saved_beside_the_outline_and_finished_rows_win():
    outline = ConceptOutline(
        modules=[Module(slug="m1", title="One")],
        concepts=[OutlineConcept(slug=s, title=s, module="m1", level="core", summary="x", est_minutes=30) for s in ("a", "b", "c")])
    stored = outline.model_dump(mode="json") | {"details": {s: _detail(s).model_dump(mode="json") for s in ("a", "b")}}
    session = QueueSession(
        Rows([("{}", stored, {})]), Rows([]),
        Rows([{"slug": "b", "description": "from the table", "why_it_matters": "w", "relates_to_summary": "r",
               "key_terms": [], "interview_questions": "[]"}]))
    progress = asyncio.run(repo.load_resume_state(session, uuid4(), "u")).progress
    assert set(progress.details) == {"a", "b"} and progress.details["b"].description == "from the table"


@pytest.mark.parametrize("on, minutes", [(False, 20), (True, 35)])
def test_a_planning_job_counts_as_running_for_longer_than_its_own_time_limit(monkeypatch, real_admit, on, minutes):
    seen = {}

    async def fake_usage(_session, _user, _start, stuck):
        seen["stuck"] = stuck
        raise LookupError

    async def no_lock(*_a):
        return None

    monkeypatch.setattr(quota, "get_settings", lambda: _settings(on))
    monkeypatch.setattr(quota_repo, "lock_user", no_lock, raising=False)
    monkeypatch.setattr(quota_repo, "usage_of", fake_usage)
    with pytest.raises(LookupError):
        asyncio.run(quota.admit(None, str(uuid4()), "generate"))
    assert seen["stuck"] == minutes
