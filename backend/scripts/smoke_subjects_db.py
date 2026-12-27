"""
smoke_subjects_db.py - the subject form's SQL on a real Postgres, on a LOCAL copy only, and rolled back.

Why this file exists: the route tests use an in-memory stand-in for the database. This shows that the real statements fit the real tables: a
prepared subject is copied, the personal part moves topics up and adds its own module, the screens' queries read it, "My data" lists the form and
deleting removes it. It refuses to run unless DATABASE_URL points at this PC. No model, no YouTube, no web search.

Run from backend/:  set DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:55432/copy  then  python -m scripts.smoke_subjects_db
(exit 1 if a check fails, 2 if it did not run)
"""
import asyncio
import sys
from uuid import UUID

from app.algorithms import personal
from app.db import core_repo, erase_repo, path_repo, repo, subjects_repo
from app.db.session import engine
from app.llm import gateway
from app.schemas.subjects import ExtraNote, TopicNote
from app.settings import get_settings
from scripts.rollback_only import rollback_only
from scripts.smoke_cores_db import LOCAL, no_model, publish, rows, same
from scripts.smoke_curated_db import FAILURES
from tests.fakes_cores import alpha


async def scenario(factory) -> None:
    user = str((await rows(factory, "select user_id from roadmaps order by created_at limit 1"))[0][0])
    await publish(factory, alpha())
    analysis = {"scope": "some", "built": "Zeta Alpha", "core": "ztest-alpha", "subjects": [], "texts": []}
    async with factory() as session, session.begin():
        rid = (await core_repo.copy_core(session, user, "ztest-alpha")).roadmap_id
        roadmap = UUID(rid)
        await subjects_repo.set_intake(session, roadmap, '{"topics": ["Zeta Alpha"], "weekly_hours": 6}')
        await subjects_repo.save_analysis(session, roadmap, analysis)
        job = await subjects_repo.create_job(session, roadmap, user)
        await subjects_repo.set_personal(session, roadmap, "ztest-alpha", {"state": "pending"})
        await repo.update_job(session, job, status="running", stage="fitting")

    async with factory() as session:
        built = await subjects_repo.load_built(session, roadmap, user)
        same("the form is read back with its stage and job", (built["analysis"]["built"], built["stages"][0]["plan"]["personal"],
              built["job"]["status"], built["intake"]["weekly_hours"]), ("Zeta Alpha", {"state": "pending"}, "running", 6))
        same("the copied version is still recorded beside it", built["stages"][0]["plan"]["core"], {"subject": "ztest-alpha", "version": 1})
        topics = await subjects_repo.topics(session, roadmap, "ztest-alpha")
        same("its topics, by their ids in the subject", [t["slug"] for t in topics], ["one", "two", "three"])
        same("a stranger reads nothing", await subjects_repo.load_built(session, roadmap, "00000000-0000-4000-8000-000000000000"), None)

    why = personal.Why("job_description", "made-up words")
    checked = personal.Checked(raised={"three": why, "not-a-topic": why},
                               added=[personal.Extra("Zorb pooling", "core", ("one", "nothing"), why), personal.Extra("Zorb limits", "advanced", (), why)])
    notes = {"Zorb pooling": ExtraNote(title="Zorb pooling", description="A made-up note.", questions=[{"question": "What is it?"}])}
    async with factory() as session, session.begin():
        same("personal part written", await subjects_repo.apply_personal(session, roadmap, "ztest-alpha", checked, notes), (1, 2))
        await subjects_repo.add_note(session, topics[0]["id"], {"kind": "known", "reason_from": "known", "quote": "Quorble"})
        await subjects_repo.add_note(session, topics[0]["id"], {"kind": "known", "reason_from": "known", "quote": "Quorble"})
        await subjects_repo.set_personal(session, roadmap, "ztest-alpha", {"state": "done", "raised": 1, "added": 2})

    async with factory() as session:
        view = await repo.load_roadmap(session, roadmap, user)
        path = await path_repo.load_path(session, roadmap, user)
        same("the added topics are a module of their own, last", [m.title for m in view.modules][-1], subjects_repo.EXTRAS_TITLE)
        same("positions stay 1 to 5, what 'three' needs stays before it, added topics last",
              ([s.position for s in path.steps], [s.concept_slug for s in path.steps]),
              ([1, 2, 3, 4, 5], ["ztest-alpha.one", "ztest-alpha.two", "ztest-alpha.three", "ztest-alpha.you-1", "ztest-alpha.you-2"]))
        same("added topics are not prepared, so 'Prepare this module' applies", [s.built for s in path.steps][-2:], [False, False])
        same("an added topic links only to a real one", [(e.source, e.target) for e in view.edges if e.target.endswith("you-1")],
              [("ztest-alpha.one", "ztest-alpha.you-1")])
        found, prepared, module = await subjects_repo.notes_of(session, roadmap)
        kinds = sorted(TopicNote.model_validate(n).kind for entries in found.values() for n in entries)
        same("reasons are kept on the concepts, each kind once", kinds, ["extra", "extra", "known", "raised"])
        same("prepared concepts and the added module are known", (len(prepared), str(module)), (2, str(view.modules[-1].id)))
        stored, _, _ = await erase_repo.stored(session, user)
        same("My data says the form is stored", next(r["form"] for r in stored if str(r["id"]) == rid), True)
    same("raised topics are must-know, nothing is lowered", [tuple(r) for r in await rows(
        factory, """select slug, priority from concepts where roadmap_id = cast(:r as uuid) and slug not like '%you-%' order by slug""", r=rid)],
          [("ztest-alpha.one", "must"), ("ztest-alpha.three", "must"), ("ztest-alpha.two", "good")])

    async with factory() as session, session.begin():
        await repo.update_job(session, job, status="done", stage="done")
    async with factory() as session, session.begin():
        await erase_repo.erase_roadmap(session, user, roadmap, 30)
    same("deleted: nothing of the form is left", [tuple(r) for r in await rows(
        factory, "select analysis::text, title from roadmaps where id = cast(:r as uuid)", r=rid)], [("{}", "")])
    same("deleted: its stages and concepts are gone", await rows(
        factory, """select 1 from roadmap_stages where roadmap_id = cast(:r as uuid)
                    union all select 1 from concepts where roadmap_id = cast(:r as uuid)""", r=rid), [])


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
