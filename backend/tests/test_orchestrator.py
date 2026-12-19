"""
test_orchestrator.py - the LangGraph run: for each module resolve -> fill gaps -> build path, then the review loop. Skips what is already done
(that is the checkpoint: our own saved state), stops on a quota error, resumes by running again. Fakes only.
"""
import asyncio

import pytest

from app.ingestion.ledger import BudgetExceeded
from app.pipeline.orchestrator import ModuleProgress, OrchestratorDeps, run_roadmap
from app.schemas.review import ReviewRecord, ReviewRound


class World:
    def __init__(self, modules=("m1", "m2", "m3"), progress=None, reviewed=False):
        self.modules = list(modules)
        self.progress = {m: (progress or {}).get(m, ModuleProgress(total=4, resolved=0, built=0)) for m in modules}
        self.reviewed, self.calls, self.fail_on, self.stages = reviewed, [], None, []

    async def module_ids(self, roadmap_id, user_id):
        return self.modules

    async def module_progress(self, roadmap_id, module_id):
        return self.progress[module_id]

    async def is_reviewed(self, roadmap_id):
        return self.reviewed

    def step(self, name):
        async def run(module_id):
            self.calls.append((name, module_id))
            if self.fail_on == (name, module_id):
                raise BudgetExceeded("supadata_credits", 90, 1, 90)
            p = self.progress[module_id]
            if name == "resolve":
                self.progress[module_id] = ModuleProgress(p.total, p.total, p.built)
            if name == "build":
                self.progress[module_id] = ModuleProgress(p.total, p.resolved, p.total)
            return {"credits_used": 1 if name == "resolve" else 0, "units_used": 10 if name == "resolve" else 0,
                    "educator_vetoes": 1 if name == "build" else 0, "educator_segments_reviewed": 4 if name == "build" else 0}
        return run

    async def review(self):
        self.calls.append(("review", ""))
        return ReviewRecord(rounds=[ReviewRound(round=1)], known_gaps=[])

    def deps(self):
        return OrchestratorDeps(store=self, resolve=self.step("resolve"), fill=self.step("fill"), build=self.step("build"), review=self.review)


def go(world):
    async def on_stage(name):
        world.stages.append(name)
    return asyncio.run(run_roadmap(world.deps(), roadmap_id="r", user_id="u", on_stage=on_stage))


def test_a_full_run_goes_module_by_module_in_order_then_reviews():
    w = World()
    counts = go(w)
    assert w.calls == [(s, m) for m in ("m1", "m2", "m3") for s in ("resolve", "fill", "build")] + [("review", "")]
    assert counts["modules"] == 3 and counts["modules_done"] == 3 and counts["credits_used"] == 3 and counts["units_used"] == 30
    assert counts["educator_vetoes"] == 3 and counts["educator_segments_reviewed"] == 12 and counts["educator_veto_rate_percent"] == 25
    assert w.stages[0] == "module 1/3: resolving" and w.stages[-1] == "reviewing"


def test_finished_modules_are_skipped_after_a_restart_and_a_finished_review_is_not_repeated():
    done = ModuleProgress(total=4, resolved=4, built=4)
    w = World(progress={"m1": done, "m2": ModuleProgress(4, 4, 0)}, reviewed=True)
    counts = go(w)
    assert w.calls == [("fill", "m2"), ("build", "m2"), ("resolve", "m3"), ("fill", "m3"), ("build", "m3")]
    assert counts["modules_skipped"] == 1 and counts["review_skipped"] == 1


def test_a_quota_error_stops_the_run_and_what_finished_is_kept():
    w = World()
    w.fail_on = ("resolve", "m2")
    with pytest.raises(BudgetExceeded):
        go(w)
    assert w.calls[-1] == ("resolve", "m2") and ("resolve", "m3") not in w.calls and w.progress["m1"].built == 4
    w.fail_on = None                                   # the same request again resumes: module 1 is skipped, 2 and 3 run
    w.calls.clear()
    counts = go(w)
    assert w.calls[0] == ("resolve", "m2") and counts["modules_skipped"] == 1


def test_a_roadmap_with_no_modules_is_an_error():
    with pytest.raises(LookupError):
        go(World(modules=()))
