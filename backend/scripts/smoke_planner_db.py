"""
smoke_planner_db.py - the SQL that planning uses to save its work, against the real database, inside a transaction that is rolled back.

Why: the unit tests use a fake database, so only this shows that the SQL is valid and reads back: module details merged into `roadmaps.outline`,
the area-by-area planner's steps merged into `roadmaps.plan`, its priorities and study order, a partial save, and a graph larger than 80 concepts.
No outside calls, no quota. Exit 1 if a check fails.  Run: python -m scripts.smoke_planner_db
"""
import asyncio
import sys

from sqlalchemy import text

from app.agents.architect import ArchitectProgress
from app.db import repo
from app.db.session import SessionLocal
from app.schemas.graph import Concept, ConceptDetail, ConceptOutline, Edge, Module, OutlineConcept
from app.schemas.planner import PlannedGraph, PlannedOutline
from app.schemas.profile import Intake
from app.settings import get_settings


def _detail(slug: str) -> ConceptDetail:
    return ConceptDetail(slug=slug, description=f"about {slug}", why_it_matters="w", relates_to_summary="r")


async def _area_planner_checks(session, user_id: str) -> bool:
    """The new planner's writes: saved steps, a partial save in its own order, then the whole (larger) graph over it."""
    roadmap_id, _job = await repo.create_roadmap_and_job(session, user_id, Intake(topics=["smoke test"]))
    await repo.merge_plan(session, roadmap_id, {"planner": "areas"})
    await repo.merge_plan(session, roadmap_id, {"topics.a1": {"reply": "first", "note": "é"}})
    await repo.merge_plan(session, roadmap_id, {"topics.a2": {"reply": "second"}})           # must not replace the keys before it
    plan = (await repo.load_resume_state(session, roadmap_id, user_id)).plan
    ok = _check("plan steps read back", plan == {"planner": "areas", "topics.a1": {"reply": "first", "note": "é"}, "topics.a2": {"reply": "second"}})

    modules = [Module(slug=f"m{i}", title=f"Area {i}") for i in range(1, 23)]                # 22 areas and 110 topics: over the old limits
    outline = [OutlineConcept(slug=f"c{i}", title=f"Topic {i}", module=f"m{i // 5 + 1}", level="core", summary="x", est_minutes=30)
               for i in range(110)]
    order = [c.slug for c in reversed(outline)]                                              # not the order that would be worked out from the graph
    priorities = {slug: ("must" if n <= 40 else "optional", n) for n, slug in enumerate(order, 1)}
    progress = ArchitectProgress(outline=PlannedOutline(modules=modules, concepts=outline), details={"c0": _detail("c0")})
    await repo.save_partial(session, roadmap_id, progress, order=order)
    await repo.set_concept_priority(session, roadmap_id, priorities)
    ok &= _check("partial plan: order and priorities", await _saved(session, roadmap_id) == [(s, *priorities[s]) for s in order])

    concepts = [Concept(**c.model_dump(exclude={"summary"}), **_detail(c.slug).model_dump(exclude={"slug"})) for c in outline]
    graph = PlannedGraph(modules=modules, concepts=concepts, edges=[Edge(source="c0", target="c1", kind="prerequisite")])
    await repo.save_graph(session, roadmap_id, graph, order)                                 # replaces the partial rows, as a retry does
    await repo.set_concept_priority(session, roadmap_id, priorities)
    ok &= _check("whole plan: order and priorities", await _saved(session, roadmap_id) == [(s, *priorities[s]) for s in order])
    view = await repo.load_roadmap(session, roadmap_id, user_id)
    ok &= _check("110 concepts in 22 areas open as a roadmap",
                 (len(view.concepts), len(view.modules), len(view.edges), view.study_order == order) == (110, 22, 1, True))
    return ok


async def _saved(session, roadmap_id) -> list[tuple]:
    rows = await session.execute(text("""select c.slug, c.priority, c.rank from path_steps p join concepts c on c.id = p.concept_id
                                         where p.roadmap_id = cast(:r as uuid) order by p.position"""), {"r": str(roadmap_id)})
    return [tuple(row) for row in rows]


def _check(what: str, ok: bool) -> bool:
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    return ok


async def main() -> int:
    user_id = get_settings().dev_user_id
    if not user_id:
        print("DEV_USER_ID is not set; this check needs an existing user.")
        return 1
    outline = ConceptOutline(modules=[Module(slug="m1", title="One")], concepts=[
        OutlineConcept(slug=s, title=s, module="m1", level="core", summary="x", est_minutes=30) for s in ("a", "b")])
    async with SessionLocal() as session:
        try:
            roadmap_id, _job = await repo.create_roadmap_and_job(session, user_id, Intake(topics=["smoke test"]))
            await repo.save_outline(session, roadmap_id, outline)
            await repo.save_details(session, roadmap_id, {"a": _detail("a")})
            await repo.save_details(session, roadmap_id, {"b": _detail("b")})   # merged in, "a" must survive
            state = await repo.load_resume_state(session, roadmap_id, user_id)
            found = sorted(state.progress.details)
            ok = found == ["a", "b"] and state.progress.outline == outline
            print(f"{'PASS' if ok else 'FAIL'}: details read back = {found}, outline unchanged = {state.progress.outline == outline}")
            ok &= await _area_planner_checks(session, user_id)
        finally:
            await session.rollback()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
