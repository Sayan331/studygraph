"""
smoke_subjects_db.py - the subject form's SQL on a real Postgres, on a LOCAL copy only, and rolled back.

Why this file exists: the route tests use an in-memory stand-in for the database. This shows that the real statements fit the real tables: a
prepared subject is copied, the personal part moves topics up and adds its own module, the screens' queries read it, "My data" lists the form and
deleting removes it. Then a roadmap of two planned subjects is written stage by stage, read by the stage screens, counted by the quotas,
stopped and deleted. It refuses to run unless DATABASE_URL points at this PC. No model, no YouTube, no web search.

Run from backend/:  set DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:55432/copy  then  python -m scripts.smoke_subjects_db
(exit 1 if a check fails, 2 if it did not run)
"""
import asyncio
import sys
from datetime import datetime, timezone
from uuid import UUID

from app.algorithms import personal
from app.db import core_repo, erase_repo, path_repo, quota_repo, repo, stage_view_repo, stages_repo, subjects_repo
from app.db.session import engine
from app.llm import gateway
from app.schemas.graph import ConceptDetail, ConceptOutline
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


def outline(key: str) -> ConceptOutline:
    return ConceptOutline(
        modules=[{"slug": "m1", "title": f"{key} basics"}, {"slug": "m2", "title": f"{key} more"}],
        concepts=[{"slug": f"{key}-{n}", "title": f"{key} topic {n}", "module": "m1" if n < 3 else "m2", "level": "core", "summary": "Made up.",
                   "est_minutes": 30, "market_weight": 0.5} for n in (1, 2, 3)],
        edges=[{"source": f"{key}-1", "target": f"{key}-2", "kind": "prerequisite"}])


async def staged(factory) -> None:
    """A roadmap of two planned subjects, written, read, counted, stopped and deleted."""
    user = str((await rows(factory, "select user_id from roadmaps order by created_at limit 1"))[0][0])
    since = datetime(2000, 1, 1, tzinfo=timezone.utc)
    async with factory() as session:
        before = await quota_repo.usage_of(session, user, since, 30)
        planned = await stages_repo.stages_planned_today(session, user)

    async with factory() as session, session.begin():
        roadmap = await stages_repo.create_roadmap(session, user, title="Alpha, Beta", topics=["Alpha", "Beta"],
                                                   intake_json='{"topics": ["Alpha", "Beta"], "weekly_hours": 6}', planner="architect")
        for position, slug in enumerate(("alpha", "beta"), 1):
            await stages_repo.add_stage(session, roadmap, slug=slug, title=slug.title(), position=position, level="beginner", reason="asked",
                                        plan={"listed": position})
        job = await subjects_repo.create_job(session, roadmap, user)
        await subjects_repo.save_analysis(session, roadmap, {"scope": "complete", "subjects": []})
        await repo.update_job(session, job, status="running", counts={"stages_planned": 2})
    rid = {"r": str(roadmap)}

    async with factory() as session, session.begin():
        await stages_repo.set_stage(session, roadmap, "alpha", state="planning", patch={"a": 1})
        await stages_repo.set_stage(session, roadmap, "alpha", patch={"b": 2}, basic=True)
        await stages_repo.add_saved_steps(session, roadmap, "alpha", {"areas": ["x"]})
        await stages_repo.add_saved_steps(session, roadmap, "alpha", {"topics": ["y"]})
        same("nothing written yet", await stages_repo.has_content(session, roadmap, "alpha"), False)
    stored = (await rows(factory, "select state, basic, plan from roadmap_stages where roadmap_id = cast(:r as uuid) and slug = 'alpha'", **rid))[0]
    plan = stage_view_repo._json(stored[2])
    same("a stage keeps its state, its mark and every key of its plan", (stored[0], stored[1], plan["listed"], plan["a"], plan["b"], plan["saved"]),
         ("planning", True, 1, 1, 2, {"areas": ["x"], "topics": ["y"]}))

    async with factory() as session, session.begin():
        await stages_repo.write_stage(session, roadmap, "alpha", outline("alpha"), ["alpha-1", "alpha-2", "alpha-3"],
                                      {"alpha-1": ("must", 1)}, [])
        first = await stages_repo.existing_topics(session, roadmap, "beta")
        await stages_repo.write_stage(session, roadmap, "beta", outline("beta"), ["beta-1", "beta-2", "beta-3"], {},
                                      [(first[2]["id"], "beta-1")])
        await stages_repo.set_stage(session, roadmap, "alpha", state="ready")
        await stages_repo.set_status(session, roadmap)
    async with factory() as session:
        same("earlier subjects' topics are offered for comparison", [(t["stage"], t["title"]) for t in first],
             [("alpha", "alpha topic 1"), ("alpha", "alpha topic 2"), ("alpha", "alpha topic 3")])
        same("which subject needs which", await stages_repo.stage_needs(session, roadmap), {"beta": {"alpha"}})
        same("topics, written and minutes per subject", await stages_repo.stage_counts(session, roadmap), {"alpha": (3, 0, 90), "beta": (3, 0, 90)})
        same("usable as soon as one subject is ready", (await rows(factory, "select status from roadmaps where id = cast(:r as uuid)", **rid))[0][0],
             "ready")

    async with factory() as session, session.begin():
        await stages_repo.reorder(session, roadmap, ["beta", "alpha"])
    async with factory() as session:
        path = await path_repo.load_path(session, roadmap, user)
        view = await repo.load_roadmap(session, roadmap, user)
        same("reordering moves whole subjects: steps", [s.concept_slug for s in path.steps][:4], ["beta.beta-1", "beta.beta-2", "beta.beta-3", "alpha.alpha-1"])
        same("and modules", [m.title for m in view.modules], ["beta basics", "beta more", "alpha basics", "alpha more"])
        same("positions stay 1 to 6", [s.position for s in path.steps], [1, 2, 3, 4, 5, 6])
    async with factory() as session, session.begin():
        await stages_repo.reorder(session, roadmap, ["alpha", "beta"])

    detail = ConceptDetail(slug="alpha-1", description="Made-up text.", why_it_matters="Why.", relates_to_summary="To the rest.",
                           key_terms=["a", "b"], interview_questions=[])
    async with factory() as session, session.begin():
        same("notes written once", await stages_repo.write_content(session, roadmap, "alpha", {"alpha-1": detail, "nothing": detail}), 1)
        same("and never over existing ones", await stages_repo.write_content(session, roadmap, "alpha", {"alpha-1": detail}), 0)
        notes_job = await stages_repo.create_notes_job(session, roadmap, user, "alpha")
    async with factory() as session:
        topics = await stages_repo.stage_concepts(session, roadmap, "alpha")
        same("a subject's topics for the notes writer", [(t["slug"], t["module"], t["written"]) for t in topics],
             [("alpha-1", "m1", True), ("alpha-2", "m1", False), ("alpha-3", "m2", False)])
        active = await stages_repo.active_jobs(session, roadmap)
        same("running jobs, with the notes job's subject", sorted((j["kind"], j["stage_slug"]) for j in active),
             [("build_stages", None), ("write_notes", "alpha")])
        same("a running job is active", await stages_repo.job_active(session, notes_job), True)
        same("a build does not block a module", (await repo.has_active_job(session, roadmap, besides_builds=True),
              await repo.has_active_job(session, roadmap)), (True, True))

        after = await quota_repo.usage_of(session, user, since, 30)
        same("quotas: one roadmap, one job (notes apart), two running, one of them a build",
             (after.roadmaps_today - before.roadmaps_today, after.jobs_today - before.jobs_today, after.question_jobs_today - before.question_jobs_today,
              after.running_jobs - before.running_jobs, after.running_builds - before.running_builds), (1, 1, 1, 2, 1))
        same("subjects planned today", await stages_repo.stages_planned_today(session, user) - planned, 2)
        same("the number of subjects, for the credit limit", (await quota_repo.subjects_of_job(session, str(job)),
              await quota_repo.subjects_of_roadmap(session, str(roadmap))), (2, 2))

        overview = await stage_view_repo.load_overview(session, roadmap, user)
        same("the stage screens list every subject with its state", [(s.id, s.state, len(s.modules), s.unwritten) for s in overview.stages],
             [("alpha", "ready", 2, 2), ("beta", "waiting", 2, 3)])
        same("and the links between modules", len(overview.links), 1)
        stage = await stage_view_repo.load_stage(session, roadmap, "beta", user)
        same("one subject: its topics, steps and what it needs from outside",
             (len(stage.roadmap.concepts), len(stage.steps), [(o.direction, o.slug, o.stage_id) for o in stage.outside]),
             (3, 3, [("needs", "alpha.alpha-3", "alpha")]))
        same("a stranger sees neither", (await stage_view_repo.load_overview(session, roadmap, "00000000-0000-4000-8000-000000000000"),
              await stage_view_repo.load_stage(session, roadmap, "beta", None)), (None, None))

    async with factory() as session, session.begin():
        same("stop ends both jobs", await stages_repo.stop_jobs(session, roadmap), 2)
        await stages_repo.set_stage(session, roadmap, "beta", state="planning")
    async with factory() as session:
        same("a stopped job is not active", await stages_repo.job_active(session, job), False)
        overview = await stage_view_repo.load_overview(session, roadmap, user)
        same("'planning' with no build running reads as paused", overview.stages[1].state, "paused")
        same("the stopped notes job's reason is offered", overview.stages[0].notes_error, stages_repo.STOPPED)

    async with factory() as session, session.begin():
        await erase_repo.erase_roadmap(session, user, roadmap, 30)
    same("deleted: its stages, modules and concepts are gone", await rows(
        factory, """select 1 from roadmap_stages where roadmap_id = cast(:r as uuid)
                    union all select 1 from modules where roadmap_id = cast(:r as uuid)
                    union all select 1 from concepts where roadmap_id = cast(:r as uuid)""", **rid), [])


async def run() -> int:
    url = engine.url
    if url.host not in LOCAL:
        print(f"This runs on a local copy only. DATABASE_URL points at {url.host}: nothing was done.")
        return 2
    gateway._request = no_model
    get_settings().subject_cores = True
    async with rollback_only(engine) as factory:
        await scenario(factory)
    async with rollback_only(engine) as factory:
        await staged(factory)
    await engine.dispose()
    print(f"\n{'ALL CHECKS PASSED' if not FAILURES else f'{len(FAILURES)} CHECKS FAILED: {FAILURES}'} (rolled back)")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
