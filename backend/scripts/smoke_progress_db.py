"""Check progress SQL inside a rolled-back transaction."""
import asyncio
from uuid import UUID

from sqlalchemy import text

from app.db import path_repo, progress_repo, repo
from app.db.session import SessionLocal, engine
from app.settings import get_settings

ROADMAP = UUID("b03300fa-df93-4e8b-ae31-86a673012a23")
STRANGER = "00000000-0000-0000-0000-000000000000"


async def count_rows(session) -> int:
    return int((await session.execute(text("select count(*) from progress"))).scalar())


async def main() -> None:
    user = get_settings().dev_user_id
    async with SessionLocal() as session:
        before = await count_rows(session)
        # Mark the sample private to test ownership rules; rollback restores it.
        await session.execute(text("update roadmaps set is_sample = false where id = cast(:r as uuid)"), {"r": str(ROADMAP)})
        c1, c2 = [UUID(str(r[0])) for r in (await session.execute(
            text("select id from concepts where roadmap_id = cast(:r as uuid) order by slug limit 2"), {"r": str(ROADMAP)})).all()]
        first = await progress_repo.set_done(session, ROADMAP, c1, user, True)
        again = await progress_repo.set_done(session, ROADMAP, c1, user, True)
        second = await progress_repo.set_done(session, ROADMAP, c2, user, True)
        print(f"tick c1: done={first.done} progress={first.progress.done}/{first.progress.total} = {first.progress.percent}%")
        print(f"tick c1 again: still {again.progress.done} done (idempotent) | tick c2: {second.progress.done} done, {second.progress.percent}%")
        rows_inside = await count_rows(session)
        untick = await progress_repo.set_done(session, ROADMAP, c1, user, False)
        status = (await session.execute(text("select status from progress where user_id = cast(:u as uuid) and concept_id = cast(:c as uuid)"),
                                        {"u": user, "c": str(c1)})).scalar()
        print(f"untick c1: done={untick.done}, summary now {untick.progress.done} done; the row is kept with status '{status}'")

        view = await repo.load_roadmap(session, ROADMAP, user)
        path = await path_repo.load_path(session, ROADMAP, user)
        marked = [s.concept_slug for s in path.steps if s.done]
        print(f"GET roadmap progress: {view.progress.done}/{view.progress.total} | path progress: {path.progress.done}/{path.progress.total} | steps marked done: {marked}")
        mine = [r for r in await progress_repo.list_roadmaps(session, user) if r.id == ROADMAP][0]
        print(f"My roadmaps row: {mine.title!r} status={mine.status} modules={mine.modules} prepared={mine.prepared_modules} concepts={mine.concepts} done={mine.done} {mine.percent}%")
        print("another learner ticking my concept:", await progress_repo.set_done(session, ROADMAP, c2, STRANGER, True), "(None = refused)")
        print("another learner's list:", await progress_repo.list_roadmaps(session, STRANGER))

        module = (await session.execute(text("select module_id from concepts where id = cast(:c as uuid)"), {"c": str(c1)})).scalar()
        job_id = await repo.create_fill_job(session, ROADMAP, user, kind="run_roadmap", module_id=module)
        await session.execute(text("update jobs set created_at = clock_timestamp() where id = cast(:j as uuid)"), {"j": str(job_id)})
        await repo.update_job(session, job_id, status="failed", counts={"gaps": 1})
        latest = (await repo.load_roadmap(session, ROADMAP, user)).latest_job
        listed = [r for r in await progress_repo.list_roadmaps(session, user) if r.id == ROADMAP][0].latest_job
        ok = all(j is not None and j.id == job_id and j.status == "failed" and j.module_id == module for j in (latest, listed))
        print(f"latest job on the roadmap and in the list, with its module: {'ok' if ok else 'WRONG'} | stranger: {await repo.latest_job(session, ROADMAP, STRANGER)}")
        await session.execute(text("update roadmaps set is_sample = true where id = cast(:r as uuid)"), {"r": str(ROADMAP)})
        print("the sample never carries a job:", (await repo.load_roadmap(session, ROADMAP, user)).latest_job)
        await session.rollback()
    async with SessionLocal() as session:
        after = await count_rows(session)
    print(f"progress rows before / inside / after rollback: {before} / {rows_inside} / {after}", "-> unchanged" if before == after else "-> CHANGED!")
    await engine.dispose()


asyncio.run(main())
