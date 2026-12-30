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
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError, resolve_model
from app.db.repo import ResumeState
from app.pipeline import runner
from app.schemas.graph import Concept, ConceptDetail, ConceptGraph, ConceptOutline, Module, OutlineConcept
from app.schemas.profile import Intake

SECRET = "sk-super-secret-key"


def _call(model="m", finish="stop", fallback=False, ok=True):
    """What the gateway does for every provider request: add a record to the job's list."""
    gateway.call_recorder.get().append(CallRecord(
        model=model, ok=ok, seconds=0.1, finish_reason=finish if ok else None, tokens_in=1,
        tokens_out=10 if ok else 0, reasoning_tokens=3 if ok else 0, error_kind=None if ok else "timeout", fallback=fallback))
    return None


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

    for name in ("update_job", "save_learner_profile", "save_market_snapshot", "save_graph", "save_partial",
                 "set_roadmap_status", "save_outline"):
        monkeypatch.setattr(runner.repo, name, recorder(name))

    async def fake_profile(intake, answers, *, provider, api_key, patience="interactive"):
        w.keys_seen.append(api_key)
        w.answers_seen = answers
        _call("cheap")
        return Result("PROFILE", [])

    async def fake_market(domain, role, *, provider, api_key, search=None, patience="interactive"):
        w.keys_seen.append(api_key)
        _call("cheap")
        return Result("MARKET", [])

    async def fake_build_graph(intake, profile, market, *, provider, api_key, on_progress, checkpoint, **_):
        w.keys_seen.append(api_key)
        await checkpoint(ArchitectProgress(outline=_outline()))
        return await w.arch(checkpoint)

    async def ok_arch(checkpoint):
        await checkpoint(ArchitectProgress(outline=_outline(), details={"a": _detail("a")}))
        _call(resolve_model("gemini", "strong"))
        _call("cheap", finish="length", fallback=True)
        return Result(_graph(), [])

    w.arch = ok_arch
    w.web_today, w.saved_snapshot = 0, None          # web credits the learner already used today; the market snapshot "in the database" (non-resume path)

    async def fake_web_today(_session, user_id):
        return w.web_today

    async def fake_snapshot(_session, domain):
        return w.saved_snapshot
    monkeypatch.setattr(runner.quota_repo, "web_credits_today", fake_web_today)
    monkeypatch.setattr(runner.repo, "load_latest_market_snapshot", fake_snapshot)
    monkeypatch.setattr(runner.profiler, "build_profile", fake_profile)
    monkeypatch.setattr(runner.market_analyst, "analyse", fake_market)
    monkeypatch.setattr(runner.architect, "build_graph", fake_build_graph)
    monkeypatch.setattr(runner.architect, "study_order", lambda g: ["a", "b"])
    w.factory = fake_session

    def run(**extra):
        kw = {"intake": Intake(topics=["RAG"]), **extra}
        asyncio.run(runner.run_generate_job(
            job_id=uuid4(), roadmap_id=uuid4(), user_id="u", provider="gemini",
            api_key=SECRET, session_factory=fake_session, **kw))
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
    assert c["failed_calls"] == 0
    assert [n for n, *_ in world.log].count("save_outline") == 1             # step 1 is saved once, at its first checkpoint
    assert [n for n, *_ in world.log if n.startswith("save") or n == "set_roadmap_status"] == [
        "save_learner_profile", "save_market_snapshot", "save_outline", "save_graph", "set_roadmap_status"]
    assert world.log[-2][0] == "set_roadmap_status" and world.log[-2][1][1] == "ready"


def test_gemini_3_6_backup_counts_as_strong():
    records = [CallRecord(model=gateway.GEMINI_HELIUM, ok=False, seconds=0.1, error_kind="unavailable"),
               CallRecord(model=gateway.GEMINI_HELIUM_BACKUP, ok=True, seconds=0.1),
               CallRecord(model=gateway.load_models()["gemini"]["cheap"], ok=True, seconds=0.1)]
    counts = runner.tally(records, "gemini")
    assert (counts["strong_calls"], counts["cheap_calls"], counts["fallback_calls"]) == (2, 1, 0)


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


# ---------------------------------------------------------------- resume

@pytest.fixture
def resumable(world, monkeypatch):
    """`world` plus a fake saved state; `world.saved` is what the database 'holds'."""
    world.saved = ResumeState(
        intake=Intake(topics=["RAG"], target_role="ML engineer"), profile="SAVED-PROFILE",
        progress=ArchitectProgress(outline=_outline(), details={"a": _detail("a")}))
    world.market_in_db = "SAVED-MARKET"
    world.resume_arg = "unset"

    async def load_state(_session, roadmap_id, user_id):
        return world.saved

    async def load_market(_session, domain):
        return world.market_in_db

    async def fake_build_graph(intake, profile, market, *, provider, api_key, on_progress, checkpoint, resume=None, **_):
        world.resume_arg, world.seen_profile, world.seen_market, world.seen_intake = resume, profile, market, intake
        await checkpoint(resume)
        _call(resolve_model("gemini", "strong"))
        return Result(_graph(), [])

    monkeypatch.setattr(runner.repo, "load_resume_state", load_state)
    monkeypatch.setattr(runner.repo, "load_latest_market_snapshot", load_market)
    monkeypatch.setattr(runner.architect, "build_graph", fake_build_graph)
    world.profile_calls = []

    async def counting_profile(intake, answers, *, provider, api_key, patience="interactive"):
        world.profile_calls.append(intake)
        _call("cheap")
        return Result("NEW-PROFILE", [])
    monkeypatch.setattr(runner.profiler, "build_profile", counting_profile)
    return world


def test_resume_reuses_saved_work_and_only_hands_the_architect_what_is_missing(resumable):
    resumable.run(resume=True)
    assert resumable.profile_calls == []                                   # profile not rebuilt
    assert resumable.seen_profile == "SAVED-PROFILE" and resumable.seen_market == "SAVED-MARKET"
    assert resumable.seen_intake.target_role == "ML engineer"               # intake came from the database
    assert resumable.resume_arg.details.keys() == {"a"}                     # saved progress handed over
    names = [n for n, *_ in resumable.log]
    assert "save_learner_profile" not in names and "save_market_snapshot" not in names and "save_graph" in names
    last = _job_updates(resumable)[-1]
    assert last["status"] == "done" and last["counts"]["llm_calls"] == 1    # only the architect call ran


def test_resume_rebuilds_a_missing_profile_and_market(resumable, monkeypatch):
    resumable.saved.profile = None
    resumable.market_in_db = None
    resumable.run(resume=True)
    assert len(resumable.profile_calls) == 1 and resumable.seen_profile == "NEW-PROFILE"
    assert resumable.seen_market == "MARKET"                                # the fake analyst ran
    names = [n for n, *_ in resumable.log]
    assert "save_learner_profile" in names and "save_market_snapshot" in names


def test_resume_without_saved_intake_fails_cleanly(resumable):
    resumable.saved = ResumeState(intake=None, profile=None, progress=None)
    resumable.run(resume=True)
    last = _job_updates(resumable)[-1]
    assert last["status"] == "failed" and last["error"].startswith("not_resumable: ")
    assert resumable.profile_calls == []


def test_failed_job_still_reports_every_request_it_made(world):
    """Requests made before the failure (even failed ones) are in the job's counts."""
    async def fails_after_calls(checkpoint):
        _call(resolve_model("gemini", "strong"), ok=False)      # a failed attempt
        _call(resolve_model("gemini", "strong"))                # then one that worked
        raise LLMError("The model did not answer within 240s.", "timeout")
    world.arch = fails_after_calls
    world.run()
    last = _job_updates(world)[-1]
    assert last["status"] == "failed" and last["error"].startswith("timeout: ")
    c = last["counts"]
    assert (c["llm_calls"], c["failed_calls"], c["strong_calls"], c["cheap_calls"]) == (4, 1, 2, 2)   # 2 cheap + 2 strong
    assert c["modules"] == 2 and c["concepts"] == 2                                                    # progress numbers kept too


def test_outline_is_not_saved_again_on_resume(resumable):
    resumable.run(resume=True)
    assert "save_outline" not in [n for n, *_ in resumable.log]


def test_the_followup_answers_in_the_intake_reach_the_profiler_as_question_to_answer(world):
    from app.schemas.profile import ProfilerAnswer
    world.run(intake=Intake(topics=["RAG"], answers=[ProfilerAnswer(question="Do you know Python?", answer="Yes, 2 years"),
                                                      ProfilerAnswer(question="Hours per week?", answer="12")]))
    assert world.answers_seen == {"Do you know Python?": "Yes, 2 years", "Hours per week?": "12"}


def test_no_answers_means_an_empty_dict(world):
    world.run()
    assert world.answers_seen == {}


# ---------------------------------------------------------------- the generate job saves its own web-search credits

def _spending_market(monkeypatch, world, per_search=1, searches=2, then_fail=False):
    """The market analyst makes `searches` real-looking searches through the ledger the runner gave the search provider."""
    from app.ingestion.ledger import MemoryLedger
    shared = MemoryLedger()
    world.shared_ledger = shared

    class Search:
        def __init__(self, ledger):
            self.ledger = ledger

        async def search(self, query, max_results):
            await self.ledger.spend("web_searches", per_search)
            return []

    monkeypatch.setattr(runner, "DbLedger", lambda factory: shared)
    monkeypatch.setattr(runner, "market_search", lambda factory, ledger=None: Search(ledger))

    async def analyse(domain, role, *, provider, api_key, search=None, patience="interactive"):
        for _ in range(searches):
            await search.search("q", 3)
        if then_fail:
            raise LLMError("The provider is overloaded right now.", "unavailable")
        _call("cheap")
        return Result("MARKET", [])
    monkeypatch.setattr(runner.market_analyst, "analyse", analyse)


def test_a_finished_generate_job_saves_the_web_credits_it_spent(world, monkeypatch):
    _spending_market(monkeypatch, world, per_search=1, searches=2)
    world.run()
    final = _job_updates(world)[-1]
    assert final["status"] == "done" and final["counts"]["web_credits_used"] == 2


def test_credits_are_counted_not_searches(world, monkeypatch):
    _spending_market(monkeypatch, world, per_search=2, searches=2)                  # "advanced" depth: 2 credits a search
    world.run()
    assert _job_updates(world)[-1]["counts"]["web_credits_used"] == 4


def test_a_failed_generate_job_still_saves_the_credits_it_spent(world, monkeypatch):
    """A job that fails after its searches (provider overloaded) has still spent those credits: they count."""
    _spending_market(monkeypatch, world, per_search=1, searches=2, then_fail=True)
    world.run()
    last = _job_updates(world)[-1]
    assert last["status"] == "failed" and last["counts"]["web_credits_used"] == 2


def test_only_this_jobs_own_spend_is_counted_not_the_whole_shared_ledger(world, monkeypatch):
    _spending_market(monkeypatch, world, per_search=1, searches=1)
    import asyncio as _a
    _a.run(world.shared_ledger.spend("web_searches", 7))                              # another learner's job spent 7 meanwhile
    world.run()
    assert _job_updates(world)[-1]["counts"]["web_credits_used"] == 1


def test_a_job_with_no_web_search_saves_zero(world):
    world.run()
    assert _job_updates(world)[-1]["counts"]["web_credits_used"] == 0


def test_a_retry_that_reuses_the_saved_market_snapshot_spends_and_saves_zero(resumable):
    resumable.run(resume=True)
    assert _job_updates(resumable)[-1]["counts"]["web_credits_used"] == 0


# ---------------------------------------------------------------- a learner at the web-search cap still gets a roadmap, spending 0

def _tripwire_search(monkeypatch):
    def boom(factory, ledger=None):
        raise AssertionError("a learner at the cap must not reach the search provider")
    monkeypatch.setattr(runner, "market_search", boom)


def test_at_the_daily_web_cap_the_roadmap_is_still_built_from_model_knowledge_and_spends_zero(world, monkeypatch):
    world.web_today = 10                                                  # per_user.web_searches_per_day
    _tripwire_search(monkeypatch)
    seen = {}

    async def analyse(domain, role, *, provider, api_key, search=None, patience="interactive"):
        seen["search"] = search
        _call("cheap")
        return Result("MARKET-FROM-KNOWLEDGE", [])
    monkeypatch.setattr(runner.market_analyst, "analyse", analyse)
    world.run()
    last = _job_updates(world)[-1]
    assert last["status"] == "done" and last["counts"]["web_credits_used"] == 0
    assert seen == {"search": None}                                        # no search provider at all
    assert "save_market_snapshot" in [n for n, *_ in world.log]


def test_at_the_daily_web_cap_a_saved_snapshot_is_reused_and_the_analyst_does_not_run(world, monkeypatch):
    world.web_today, world.saved_snapshot = 10, "SAVED-MARKET"
    _tripwire_search(monkeypatch)

    async def analyse(*a, **k):
        raise AssertionError("the analyst must not run when a saved snapshot exists")
    monkeypatch.setattr(runner.market_analyst, "analyse", analyse)
    world.run()
    last = _job_updates(world)[-1]
    assert last["status"] == "done" and last["counts"]["web_credits_used"] == 0
    assert "save_market_snapshot" not in [n for n, *_ in world.log]


def test_over_the_cap_counts_as_at_the_cap(world, monkeypatch):
    world.web_today = 14                                                  # e.g. credits from jobs that ran together
    _tripwire_search(monkeypatch)
    world.run()
    assert _job_updates(world)[-1]["status"] == "done" and _job_updates(world)[-1]["counts"]["web_credits_used"] == 0


def test_with_one_credit_left_the_job_can_spend_only_one(world, monkeypatch):
    from app.ingestion.ledger import BudgetExceeded
    world.web_today = 9
    _spending_market(monkeypatch, world, per_search=1, searches=0)        # installs the fake search + shared ledger; the analyst below does the searching
    inner_spends = []
    real_spend = world.shared_ledger.spend

    async def spy(service, amount):
        inner_spends.append(amount)
        await real_spend(service, amount)
    world.shared_ledger.spend = spy

    async def analyse(domain, role, *, provider, api_key, search=None, patience="interactive"):
        for _ in range(2):                                                # the real analyst asks for two and survives a refusal
            try:
                await search.search("q", 3)
            except BudgetExceeded:
                pass
        _call("cheap")
        return Result("MARKET", [])
    monkeypatch.setattr(runner.market_analyst, "analyse", analyse)
    world.run()
    last = _job_updates(world)[-1]
    assert last["status"] == "done" and last["counts"]["web_credits_used"] == 1
    assert inner_spends == [1]                                            # the second search never reached the shared ledger


def test_a_retry_at_the_cap_with_a_saved_snapshot_spends_zero(resumable, monkeypatch):
    resumable.web_today = 10
    _tripwire_search(monkeypatch)
    resumable.run(resume=True)
    assert _job_updates(resumable)[-1]["counts"]["web_credits_used"] == 0
