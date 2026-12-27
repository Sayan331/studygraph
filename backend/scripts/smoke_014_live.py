"""
smoke_014_live.py - migration 014 on the REAL tables, under the role in DATABASE_URL, then the app's normal writes, then ROLLED BACK.

Why this file exists: smoke_erase_db.py proves deleting on temporary copies, which this role owns, so it cannot show that the real tables, their
row level security and the new triggers let the server's ordinary writes through. This does: ticks, jobs, planning, searching, the curated import,
a project, and deleting.

Read before running:
- Everything happens in ONE transaction that is always rolled back (scripts/rollback_only.py). Nothing is applied and nothing is kept.
- Until it rolls back, the changed tables are LOCKED: the live site's requests wait. It prints how long that was. It refuses to start if the
  database is busy, and gives up after 2 seconds if it cannot get a lock.
- It only works before 014 is applied.
All rows it writes are made up, under a made-up account that is rolled back too. No model, GitHub or paid call.
Run from backend/:  python -m scripts.smoke_014_live   (exit 1 if a check fails)
"""
import asyncio
import json
import re
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text

from app.db import curated_repo, erase_repo, path_repo, progress_repo, project_repo, quota_repo, repo, resources_repo
from app.db.session import engine
from app.ingestion.embedder import FakeEmbedder
from app.llm import gateway
from app.pipeline import project_runner
from app.schemas.graph import Concept, ConceptDetail, ConceptGraph, ConceptOutline, Edge, MarketSnapshot, Module, SkillWeight
from app.schemas.path import PathSegment
from app.schemas.profile import Intake, LearnerProfile
from scripts.rollback_only import rollback_only
from scripts.smoke_curated_db import FAILURES, check, edited, import_file
from tests import fakes_curated as curated_fakes
from tests.fakes_projects import FAKE_KEY, NAME, OWNER, FakeGitHub, FakeModel

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "014_m10_storage_and_delete.sql"
STUCK = 30
NEW_TABLES = ("roadmap_stages", "projects", "project_questions")
CHANGED = ("roadmaps", "concepts", "jobs", "modules", "concept_edges", "path_steps", "progress", "learner_profiles", "concept_candidates",
           "roadmap_versions")
STRUCTURE = text("""select 'column ' || table_name || '.' || column_name from information_schema.columns where table_schema = 'public'
                    union all select 'constraint ' || conname || ' ' || pg_get_constraintdef(oid) from pg_constraint
                              where connamespace = 'public'::regnamespace
                    union all select 'trigger ' || tgname || ' on ' || tgrelid::regclass::text from pg_trigger where not tgisinternal
                    union all select 'function ' || proname from pg_proc where pronamespace = 'public'::regnamespace""")


def migration_body(sql: str) -> str:
    """The migration without its own begin, commit and lock timeout: it has to run inside our transaction."""
    body, ends = re.subn(r"(?m)^(?:begin|commit);[ \t]*$", "", sql)
    body, waits = re.subn(r"(?m)^set local lock_timeout.*$", "", body)
    if (ends, waits) != (2, 1) or re.search(r"(?mi)^\s*(commit|rollback)\b", body):
        raise SystemExit("Refusing to run: the migration file is not shaped as expected (one begin, one commit, one lock timeout).")
    return body


async def scalar(session, sql: str, **params):
    return (await session.execute(text(sql), params)).scalar()


async def apply_in_transaction(factory, body: str) -> None:
    async with factory() as session:
        number = await scalar(session, "select pg_current_xact_id()::text")
        raw = await (await session.connection()).get_raw_connection()
        driver = raw.driver_connection
        if not driver.is_in_transaction():
            raise SystemExit("Refusing to run: not inside a transaction.")
        await driver.execute(body)                  # many statements in one request, so the locks are held for as short a time as possible
        if not driver.is_in_transaction() or await scalar(session, "select pg_current_xact_id()::text") != number:
            raise SystemExit("STOP: the migration ended the transaction. Check the live tables now.")
        await session.commit()


async def the_role(factory) -> None:
    print("\n-- the role and the tables")
    async with factory() as session:
        role = (await session.execute(text("""select current_user as now, session_user as login, rolsuper as superuser, rolbypassrls as bypasses_rls
                                              from pg_roles where rolname = current_user"""))).mappings().one()
        print(f"     role {role['now']} (login {role['login']}), superuser: {role['superuser']}, ignores row level security: {role['bypasses_rls']}")
        rows = (await session.execute(text("""select relname, pg_get_userbyid(relowner) as owner, relrowsecurity as rls, relforcerowsecurity as forced,
                                                     has_table_privilege('anon', oid, 'select, insert, update, delete')
                                                     or has_table_privilege('authenticated', oid, 'select, insert, update, delete') as browser
                                              from pg_class where relnamespace = 'public'::regnamespace and relname = any(:t)"""),
                                      {"t": [*NEW_TABLES, *CHANGED]})).mappings().all()
        check("the role owns every table involved", len(rows) == len(NEW_TABLES) + len(CHANGED) and all(r["owner"] == role["now"] for r in rows),
              [(r["relname"], r["owner"]) for r in rows])
        check("row level security is on, not forced on the owner", all(r["rls"] and not r["forced"] for r in rows),
              [(r["relname"], r["rls"], r["forced"]) for r in rows])
        check("the browser roles can do nothing on the three new tables", not [r["relname"] for r in rows if r["relname"] in NEW_TABLES and r["browser"]],
              [r["relname"] for r in rows if r["browser"]])


def graph() -> ConceptGraph:
    concepts = [Concept(slug=s, title=f"zz smoke concept {s}", module="m", level="core", description="d", why_it_matters="w", relates_to_summary="r",
                        est_minutes=10) for s in ("a", "b")]
    return ConceptGraph(modules=[Module(slug="m", title="zz smoke module")], concepts=concepts, edges=[Edge(source="a", target="b", kind="prerequisite")])


async def planning(factory, user: str) -> dict:
    print("\n-- a new roadmap: the planner's saves")
    intake = Intake(topics=["  zz smoke topic  "])
    detail = ConceptDetail(slug="a", description="d", why_it_matters="w", relates_to_summary="r")
    outline = ConceptOutline.model_validate({
        "modules": [{"slug": "m", "title": "zz smoke module"}],
        "concepts": [{"slug": s, "title": f"zz smoke concept {s}", "module": "m", "level": "core", "summary": "s", "est_minutes": 10, "market_weight": 0.5}
                     for s in ("a", "b")],
        "edges": [{"source": "a", "target": "b", "kind": "prerequisite"}]})
    profile = LearnerProfile(levels=[{"domain": "zz", "level": "none", "reason": "r"}], target_depth="core", feasibility="tight", feasibility_note="n")
    async with factory() as session, session.begin():
        await quota_repo.lock_user(session, user)
        rid, job = await repo.create_roadmap_and_job(session, user, intake)
        await repo.update_job(session, job, status="running", stage="planning", counts={"llm_calls": 1})
        await repo.save_learner_profile(session, rid, user, profile)
        await repo.save_market_snapshot(session, MarketSnapshot(domain="zz smoke topic", skills=[SkillWeight(skill="s", category="fundamental", weight=1)]))
        await repo.save_outline(session, rid, outline)
        await repo.save_details(session, rid, {"a": detail})
        await repo.merge_plan(session, rid, {"planner": "zz smoke"})
    async with factory() as session, session.begin():
        state = await repo.load_resume_state(session, rid, user)
        await repo.save_partial(session, rid, state.progress)
    check("a half-finished plan is saved and read back", state is not None and state.progress is not None, state)
    async with factory() as session, session.begin():
        await repo.save_graph(session, rid, graph(), ["a", "b"])
        await repo.set_concept_priority(session, rid, {"a": ("must", 1), "b": ("good", 2)})
        await repo.save_review(session, str(rid), json.dumps({"rounds": []}))
        await repo.set_roadmap_status(session, rid, "ready")
        await repo.update_job(session, job, status="done", stage="done", counts={"llm_calls": 2}, error=None)
    async with factory() as session:
        view = await repo.load_roadmap(session, rid, user)
        found = await repo.get_job(session, job, user)
    check("the finished roadmap opens with 2 concepts and its job is done", view is not None and len(view.concepts) == 2 and found.status == "done",
          (view, found))
    ids = {c.slug: c.id for c in view.concepts}
    return {"rid": rid, "job": job, "module": view.modules[0].id, "concepts": ids}


async def searching(factory, user: str, made: dict) -> list[UUID]:
    print("\n-- preparing a module: search, pick, build, fill")
    rid, module, a, b = made["rid"], str(made["module"]), str(made["concepts"]["a"]), str(made["concepts"]["b"])
    async with factory() as session:
        video = await scalar(session, "select youtube_id from resources where youtube_id is not null limit 1")
    segment = PathSegment(youtube_id=video or "vid00000001", start_s=1, end_s=90, score=0.9, coverage=3.0, depth="intro", clarity=3.0, summary="s",
                          ref="x:1-90")
    jobs = []
    async with factory() as session, session.begin():
        jobs.append(await repo.create_resolve_job(session, rid, user, module_id=made["module"]))
        await repo.update_job(session, jobs[0], status="running", stage="searching")
        await repo.record_job_rating(session, jobs[0], module, {"used": True})
        await quota_repo.record_job_credits(session, str(jobs[0]), 1, module)
        if video:
            await resources_repo.save_candidates(session, str(rid), a, [(video, 0.9, {"why": "smoke"})])
        await repo.save_path_segments(session, str(rid), a, [segment.model_dump(mode="json")])
        await repo.save_path_fallback(session, str(rid), b, [{"kind": "article", "title": "t", "url": "https://example.org/a", "summary": "s"}])
        jobs.append(await repo.create_build_job(session, rid, user, module_id=made["module"]))
        await path_repo.save_steps(session, str(rid), [path_repo.SavedStep(a, [segment], False, "why"), path_repo.SavedStep(b, [], True, "")])
        jobs.append(await repo.create_fill_job(session, rid, user, module_id=made["module"]))
        jobs.append(await repo.create_fill_job(session, rid, user, "regenerate_node", concept_id=made["concepts"]["b"]))
        for job in jobs:
            await repo.update_job(session, job, status="done", stage="done", counts={"llm_calls": 1})
    async with factory() as session:
        path = await path_repo.load_path(session, rid, user)
        credits = await quota_repo.roadmap_credits(session, str(rid), module)
    check("video candidates could be tested (a stored video exists)", bool(video), "no video in resources")
    check("the study path opens with both steps built", path is not None and [s.built for s in path.steps] == [True, True], path)
    check("the job's credit is counted", credits == (1, 1), credits)
    return jobs


async def ticking(factory, user: str, made: dict) -> None:
    print("\n-- ticks")
    async with factory() as session, session.begin():
        first = await progress_repo.set_done(session, made["rid"], made["concepts"]["a"], user, True)
        second = await progress_repo.set_done(session, made["rid"], made["concepts"]["a"], user, False)
        third = await progress_repo.set_done(session, made["rid"], made["concepts"]["b"], user, True)
    check("tick, untick, tick again", (first.progress.done, second.progress.done, third.progress.done) == (1, 0, 1),
          (first.progress, second.progress, third.progress))


async def importing(factory, user: str) -> str:
    print("\n-- the curated import")
    rid, one = await import_file(factory, None, user, curated_fakes.file_of(curated_fakes.roadmap(title="zz smoke curated")))
    changed = edited()
    changed["title"] = "zz smoke curated"
    _, two = await import_file(factory, rid, user, curated_fakes.file_of(changed))
    async with factory() as session, session.begin():
        back = await curated_repo.go_back(session, rid, seen_version=two)
        await curated_repo.set_public(session, rid, True)
        await curated_repo.set_public(session, rid, False)
    check("import, update, go back, publish, unpublish", (one, two, back) == (1, 2, 1), (one, two, back))
    return rid


async def a_project(factory, user: str) -> tuple[UUID, UUID]:
    print("\n-- a project: the real job with a made-up GitHub and a fake model")
    async with factory() as session, session.begin():
        project_id, road = await project_repo.create_project(session, user, kind="repo", name=f"{OWNER}/{NAME}",
                                                             repo_url=f"https://github.com/{OWNER}/{NAME}", my_part="zz smoke", answers={})
        job = await project_repo.create_job(session, road, user, project_id)
    model, real = FakeModel(), gateway._request
    gateway._request = model.request
    try:
        await project_runner.run_project_job(job_id=job, roadmap_id=road, project_id=project_id, user_id=user, provider="gemini",
                                             api_key="zz-fake-key", session_factory=factory, client=FakeGitHub().client(), embedder=FakeEmbedder())
    finally:
        gateway._request = real
    async with factory() as session:
        found = await repo.get_job(session, job, user)
        questions = await project_repo.questions(session, project_id)
        listed = await project_repo.listing(session, user)
        latest = await project_repo.latest_job(session, project_id, road, user)
        count = await project_repo.count_standalone(session, user)
        access = await repo.roadmap_access(session, road, user)
        mine = [r.id for r in await progress_repo.list_roadmaps(session, user)]
    check("the project job finished", found.status == "done", (found.status, found.error_kind, found.error))
    check("its questions are stored and listed", bool(questions) and count == 1 and listed[0]["questions"] == len(questions) and latest.id == job,
          (len(questions), count, listed, latest))
    check("it is a project row, not one of My roadmaps", access.is_project and road not in mine, (access, mine))
    check("the planted secret was not stored", FAKE_KEY not in json.dumps(questions, default=str))
    async with factory() as session, session.begin():
        why = next(q for q in questions if q["chain"] == "decisions")
        await project_repo.set_reason(session, project_id, why["id"], answer="a", my_reason="zz smoke reason")
    async with factory() as session:
        stored = [q for q in await project_repo.questions(session, project_id) if q["my_reason"]]
    check("'my real reason was' is saved", len(stored) == 1, stored)
    return project_id, road


async def the_limits(factory, user: str) -> None:
    async with factory() as session:
        usage = await quota_repo.usage_of(session, user, datetime.now(timezone.utc) - timedelta(days=30), STUCK)
    check("the limits count 1 roadmap (not the project, not the import) and 1 question job",
          (usage.roadmaps_today, usage.question_jobs_today, usage.running_jobs) == (1, 1, 0), usage)


async def deleting(factory, user: str, made: dict, curated: str, project: tuple[UUID, UUID]) -> None:
    print("\n-- My data and deleting")
    async with factory() as session:
        rows, _, deleted = await erase_repo.stored(session, user)
    check("My data lists the roadmap, the import and the project", len(rows) == 3 and deleted == 0, (rows, deleted))
    async with factory() as session, session.begin():
        emptied = await erase_repo.erase_roadmap(session, user, made["rid"], STUCK)
    check("deleting the roadmap works", emptied == 1, emptied)
    for name, work, kept in (
        ("a tick", lambda s: s.execute(text("insert into progress (user_id, roadmap_id, concept_id, status) values (cast(:u as uuid), cast(:r as uuid), "
                                            "cast(:c as uuid), 'done')"), {"u": user, "r": str(made["rid"]), "c": str(uuid4())}), False),
        ("a new job", lambda s: repo.create_job(s, made["rid"], user), False),
        ("the plan", lambda s: repo.merge_plan(s, made["rid"], {"planner": "late"}), False),
        ("its job row", lambda s: repo.update_job(s, made["job"], stage="late words", counts={"web_credits_used": 4, "note": "late words"}), True),
    ):
        try:
            async with factory() as session, session.begin():
                await work(session)
            refused = ""
        except Exception as exc:
            refused = str(exc)
        if kept:
            async with factory() as session:
                row = (await session.execute(text("select stage, counts::text as counts from jobs where id = cast(:j as uuid)"),
                                             {"j": str(made["job"])})).mappings().one()
            check(f"late write after delete: {name} takes the numbers and drops the words",
                  not refused and row["stage"] is None and "late words" not in row["counts"], (refused[:200], dict(row)))
        else:
            check(f"late write after delete: {name} is refused", "content was deleted" in refused, refused[:200])
    async with factory() as session, session.begin():
        rest = await erase_repo.erase_everything(session, user, STUCK)
    check("delete everything empties the project and leaves the curated roadmap", rest == 1, rest)
    async with factory() as session:
        left = await scalar(session, "select count(*) from project_questions where project_id = cast(:p as uuid)", p=str(project[0]))
        curated_left = await scalar(session, "select count(*) from concepts where roadmap_id = cast(:r as uuid)", r=curated)
    check("no question is left, the imported concepts are", left == 0 and curated_left > 0, (left, curated_left))


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    body = migration_body(MIGRATION.read_text(encoding="utf-8"))
    user = str(uuid4())
    async with engine.connect() as conn:
        before = sorted(r[0] for r in await conn.execute(STRUCTURE))
        busy = (await conn.execute(text("""select count(*) from pg_stat_activity where datname = current_database() and pid <> pg_backend_pid()
                                          and backend_type = 'client backend' and state <> 'idle'"""))).scalar()
    if any("roadmaps.erased_at" in line for line in before):
        print("Migration 014 is already applied: this test is only for before.")
        return 1
    if busy:
        print(f"The database is busy ({busy} other active connections). Nothing was done; try again in a minute.")
        return 1

    locked_for = 0.0
    try:
        async with asyncio.timeout(120):
            async with rollback_only(engine) as factory:
                async with factory() as session:
                    for setting in ("lock_timeout = '2s'", "statement_timeout = '20s'", "idle_in_transaction_session_timeout = '15s'"):
                        await session.execute(text(f"set local {setting}"))
                    await session.commit()
                async with factory() as session, session.begin():
                    await session.execute(text("insert into auth.users (id) values (cast(:u as uuid))"), {"u": user})
                started = time.perf_counter()
                try:
                    await apply_in_transaction(factory, body)
                    check("migration 014 runs on the real tables and every stored row passes its new rules", True)
                    await the_role(factory)
                    made = await planning(factory, user)
                    await searching(factory, user, made)
                    await ticking(factory, user, made)
                    curated = await importing(factory, user)
                    project = await a_project(factory, user)
                    await the_limits(factory, user)
                    await deleting(factory, user, made, curated, project)
                finally:
                    locked_for = time.perf_counter() - started
    except Exception as exc:
        where = traceback.extract_tb(exc.__traceback__)
        mine = [f for f in where if Path(f.filename).name == Path(__file__).name]
        check("every write was accepted", False, f"line {mine[-1].lineno if mine else '?'}: {type(exc).__name__}: {str(exc).splitlines()[0][:300]}")

    print(f"\nrolled back. The changed tables were locked for about {locked_for:.0f} s.")
    async with engine.connect() as conn:
        after = sorted(r[0] for r in await conn.execute(STRUCTURE))
        left = (await conn.execute(text("""select (select count(*) from auth.users where id = cast(:u as uuid))
                                                 + (select count(*) from public.roadmaps where user_id = cast(:u as uuid))
                                                 + (select count(*) from public.jobs where user_id = cast(:u as uuid))"""), {"u": user})).scalar()
    check("the live tables, constraints, triggers and functions are exactly as before", after == before, sorted(set(after) ^ set(before)))
    check("none of the made-up rows exist", left == 0, left)
    print(f"migration 014 on the live database: {'APPLIED' if any('roadmaps.erased_at' in line for line in after) else 'NOT applied'}")
    await engine.dispose()
    print(f"\n{len(FAILURES)} checks failed" if FAILURES else "\nAll checks passed.")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
