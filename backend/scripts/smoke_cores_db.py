"""
smoke_cores_db.py - publishing, copying and withdrawing subject cores on a real Postgres, on a LOCAL copy only, and rolled back.

Why this file exists: the unit tests cannot show that the copy's SQL fits the real tables, that the screens' queries can read a copy, or that
deleting still works. This does. It refuses to run unless DATABASE_URL points at this PC, and everything happens in one transaction that is
rolled back. No model, no YouTube, no web search: a call to the model fails the run.

Run from backend/:  set DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:55432/copy  then  python -m scripts.smoke_cores_db
(exit 1 if a check fails, 2 if it did not run)
"""
import asyncio
import json
import sys
from datetime import date
from uuid import UUID

from sqlalchemy import text

from app.algorithms import core_check
from app.db import core_repo, erase_repo, path_repo, progress_repo, repo
from app.db.session import engine
from app.ingestion.embedder import FakeEmbedder
from app.llm import gateway
from app.settings import get_settings
from scripts.rollback_only import rollback_only
from scripts.smoke_curated_db import FAILURES, check
from tests.fakes_cores import VIDEO, alpha, beta

LOCAL = ("127.0.0.1", "localhost")


def same(name: str, got, expected) -> None:
    check(name, got == expected, got)


async def no_model(**_):
    raise AssertionError("copying a core asked a model")


def read(data: dict):
    core, problems = core_check.read(json.dumps(data))
    assert core is not None, problems
    return core


async def publish(factory, data: dict) -> int:
    async with factory() as session, session.begin():
        return await core_repo.publish(session, read(data), similarity={}, private_terms=["nothing-to-find"], today=date(2026, 12, 27))


async def rows(factory, sql: str, **params) -> list:
    async with factory() as session:
        return list((await session.execute(text(sql), params)).all())


async def views(factory, rid: str, user: str) -> tuple:
    async with factory() as session:
        return (await repo.load_roadmap(session, UUID(rid), user), await path_repo.load_path(session, UUID(rid), user))


async def scenario(factory) -> None:
    user = str((await rows(factory, "select user_id from roadmaps order by created_at limit 1"))[0][0])
    others = [(str(i), str(u)) for i, u in await rows(factory, "select id, user_id from roadmaps where origin = 'generated' and title <> ''")]
    before = [await views(factory, rid, owner) for rid, owner in others]
    published_before = len(await rows(factory, "select 1 from field_maps"))

    await publish(factory, alpha())
    await publish(factory, beta())
    same("two made-up cores are stored beside what was there", len(await rows(factory, "select 1 from field_maps")), published_before + 2)

    # ---------- copying ----------
    async with factory() as session, session.begin():
        first = await core_repo.copy_core(session, user, "ztest-alpha")
    rid = first.roadmap_id
    same("copy: modules and topics made", (first.modules, first.concepts, first.shared), (2, 3, {}))
    roadmap, path = await views(factory, rid, user)
    same("copy: the roadmap screen reads it", (roadmap.title, len(roadmap.concepts), roadmap.status), ("Zeta Alpha", 3, "ready"))
    same("copy: the path is in prerequisite order", [s.concept_slug for s in path.steps], ["ztest-alpha.one", "ztest-alpha.two", "ztest-alpha.three"])
    one, two, three = path.steps
    same("copy: the chosen stretch and its video", ([(s.ref, s.whole) for s in one.segments], one.videos[VIDEO].title, one.watch_minutes),
          ([(f"{VIDEO}:10-70", False)], "A made-up video", 1.0))
    same("copy: note and article kept as prepared material", ([(f.kind, f.source) for f in one.fallback], [f.kind for f in two.fallback]),
          ([("note", "prepared")], ["article"]))
    same("copy: a module with no material is left to prepare", (two.built, two.gap, three.built, three.segments), (True, True, False, []))
    async with factory() as session:
        module_one, module_two = [str(m.id) for m in roadmap.modules]
        same("guard: the prepared module is known", (await repo.is_prepared_by_core(session, module_id=UUID(module_one)),
              await repo.is_prepared_by_core(session, module_id=UUID(module_two)),
              await repo.is_prepared_by_core(session, concept_id=two.concept_id)), (True, False, True))
        work = await repo.load_module_rows(session, rid, user, module_one)
        same("guard: the resolver gets no topic of a prepared module", len(work["concepts"]), 0)
        same("guard: the gap filler gets none either", await repo.gap_concept_ids(session, rid, module_one, True), set())
        same("guard: nor the path builder", len((await path_repo.load_module_input(session, rid, user, module_one)).steps), 0)
        same("guard: the reviewer sees only what is not prepared",
              [s.concept_slug for s in (await path_repo.load_path(session, UUID(rid), user, skip_prepared=True)).steps], ["ztest-alpha.three"])
        same("the other module can still be prepared", [c["slug"] for c in (await repo.load_module_rows(session, rid, user, module_two))["concepts"]],
              ["ztest-alpha.three"])
    async with factory() as session, session.begin():
        await progress_repo.set_done(session, UUID(rid), one.concept_id, user, True)
    async with factory() as session:
        mine = next(r for r in await progress_repo.list_roadmaps(session, user) if str(r.id) == rid)
        same("a tick shows in My roadmaps", (mine.done, mine.concepts), (1, 3))

    # ---------- a second core, with a topic the first already teaches ----------
    async with factory() as session, session.begin():
        second = await core_repo.copy_core(session, user, "ztest-beta", UUID(rid))
    same("overlap: the shared topic is not made twice", (second.concepts, second.shared), (2, {"again": "ztest-alpha.one"}))
    needs = {(a, b) for a, b in await rows(factory, """select s.slug, t.slug from concept_edges e join concepts s on s.id = e.source_id
             join concepts t on t.id = e.target_id where e.roadmap_id = cast(:r as uuid) and e.kind = 'prerequisite'""", r=rid)}
    same("overlap: what needed it now needs the earlier one", ("ztest-alpha.one", "ztest-beta.next") in needs, True)
    same("helps-first became a real link", ("ztest-alpha.two", "ztest-beta.next") in needs, True)
    roadmap, path = await views(factory, rid, user)
    same("overlap: one path, both stages, no topic twice", ([s.position for s in path.steps], len({s.concept_slug for s in path.steps})),
          ([1, 2, 3, 4, 5], 5))
    same("two stages are recorded with the version used", [(r[0], r[1]) for r in await rows(
        factory, "select slug, plan->'core'->>'version' from roadmap_stages where roadmap_id = cast(:r as uuid) order by position", r=rid)],
          [("ztest-alpha", "1"), ("ztest-beta", "1")])
    for subject, label in (("ztest-alpha", "the same core twice"), ("ztest-gone", "a subject with no core")):
        try:
            async with factory() as session, session.begin():
                await core_repo.copy_core(session, user, subject, UUID(rid))
            same(f"refused: {label}", "copied", "refused")
        except core_repo.CoreRefused:
            same(f"refused: {label}", "refused", "refused")

    # ---------- versions and withdrawing ----------
    changed = alpha()
    changed["concepts"][0]["description"] = "A new description."
    same("publishing again adds a version", await publish(factory, changed), 2)
    again_roadmap, again_path = await views(factory, rid, user)
    same("the copy does not change with a new version", again_roadmap.model_dump(exclude={"latest_job"}), roadmap.model_dump(exclude={"latest_job"}))
    async with factory() as session, session.begin():
        newer = await core_repo.copy_core(session, user, "ztest-alpha")
    same("a new copy gets the new version", newer.version, 2)
    async with factory() as session, session.begin():
        same("withdraw one version", await core_repo.withdraw(session, "ztest-alpha", 2), [2])
    async with factory() as session:
        same("...and the one before counts again", (await core_repo.current_cores(session))["ztest-alpha"].version, 1)
    async with factory() as session, session.begin():
        await core_repo.withdraw(session, "ztest-alpha")
    try:
        async with factory() as session, session.begin():
            await core_repo.copy_core(session, user, "ztest-alpha")
        same("withdraw stops new copies", "copied", "refused")
    except core_repo.CoreRefused:
        same("withdraw stops new copies", "refused", "refused")
    same("the earlier copy is untouched", (await views(factory, rid, user))[1].model_dump(), again_path.model_dump())

    get_settings().subject_cores = False
    try:
        async with factory() as session, session.begin():
            await core_repo.copy_core(session, user, "ztest-beta")
        same("switch off: nothing is copied", "copied", "refused")
    except core_repo.CoreRefused:
        same("switch off: nothing is copied", "refused", "refused")
    async with factory() as session:
        same("switch off: no subject is matched", (await core_repo.find_core(session, "Zeta Beta", FakeEmbedder())).kind, "none")
    get_settings().subject_cores = True
    async with factory() as session:
        found = await core_repo.find_core(session, "zeta beta", FakeEmbedder())
        same("switch on: an accepted name is matched", (found.kind, found.subjects), ("matched", ("ztest-beta",)))

    await real_core(factory, user)

    # ---------- existing roadmaps, then deleting ----------
    same(f"the {len(others)} roadmaps that were there read the same",
          [(r, p and p.model_dump()) for r, p in [await views(factory, i, u) for i, u in others]],
          [(r, p and p.model_dump()) for r, p in before])
    curated = len(await rows(factory, "select 1 from roadmaps where origin = 'curated'"))
    public = (await rows(factory, "select count(*) from concepts c join roadmaps r on r.id = c.roadmap_id where r.is_sample"))[0][0]
    async with factory() as session, session.begin():
        await erase_repo.erase_everything(session, user, 30)
    same("delete everything: no word of a copy is left", await rows(
        factory, "select 1 from concepts c join roadmaps r on r.id = c.roadmap_id where r.id = cast(:r as uuid)", r=rid), [])
    same("delete everything: its stages are gone", await rows(factory, "select 1 from roadmap_stages where roadmap_id = cast(:r as uuid)", r=rid), [])
    same("delete everything: the cores stay", len(await rows(factory, "select 1 from field_maps where map->>'subject' like 'ztest-%'")), 3)
    same("delete everything: public and curated roadmaps stay",
          (len(await rows(factory, "select 1 from roadmaps where origin = 'curated'")),
           (await rows(factory, "select count(*) from concepts c join roadmaps r on r.id = c.roadmap_id where r.is_sample"))[0][0]),
          (curated, public))


async def real_core(factory, user: str) -> None:
    """The core that is published on this local copy, if there is one, copied as a learner would get it."""
    async with factory() as session:
        real = [c for s, c in (await core_repo.current_cores(session)).items() if not s.startswith("ztest-")]
    for published in real:
        core = published.core
        async with factory() as session, session.begin():
            copied = await core_repo.copy_core(session, user, core.subject)
        roadmap, path = await views(factory, copied.roadmap_id, user)
        same(f"real core '{core.subject}': every topic copied", (copied.concepts, len(path.steps)), (len(core.concepts),) * 2)
        same(f"real core '{core.subject}': every step prepared, with a video",
              (sum(s.built for s in path.steps), sum(bool(s.segments) for s in path.steps)), (len(core.concepts),) * 2)
        print(f"     {core.title}: {len(roadmap.modules)} modules, {len(path.steps)} topics, "
              f"{sum(s.study_minutes for s in path.steps) / 60:.1f} h, first step '{path.steps[0].concept_title}'")


async def run() -> int:
    url = engine.url
    if url.host not in LOCAL:
        print(f"This runs on a local copy only. DATABASE_URL points at {url.host}: nothing was done.")
        return 2
    gateway._request = no_model
    get_settings().subject_cores = True
    async with rollback_only(engine) as factory:
        await scenario(factory)
    await engine.dispose()
    print(f"\n{'ALL CHECKS PASSED' if not FAILURES else f'{len(FAILURES)} CHECKS FAILED: {FAILURES}'} (rolled back)")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
