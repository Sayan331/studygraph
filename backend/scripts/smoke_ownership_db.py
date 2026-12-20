"""
smoke_ownership_db.py - live two-identity check: run the real ownership SQL against the real database, as an anonymous visitor, a stranger and
the roadmap's owner, and ROLL BACK so nothing stays changed.

Why this file exists: tests/test_route_access.py proves every ROUTE applies the rules, but with a faked database. This proves the SQL filters
themselves (`roadmap_access`, `load_roadmap`, `load_path`, `set_done`, `list_roadmaps`) behave as the rules say on the real tables:
  - the public sample: anyone reads it (even anonymous), its learner profile is never shown, it is never listed in "My roadmaps";
  - a stranger ticking a concept of the sample is stored under THEIR id, not the owner's;
  - a PRIVATE roadmap (made by flagging the sample private inside the transaction): anonymous and stranger get nothing from every function, the owner
    gets everything. Nothing is committed: the transaction always ends with a rollback, and we re-check the flag and the row counts afterwards.
The stranger is a throw-away row in auth.users, created and rolled back inside the same transaction. No quota is used.
Run from backend/:  python -m scripts.smoke_ownership_db     (exit code 1 if any check fails)
"""
import asyncio
import sys
from uuid import UUID, uuid4

from sqlalchemy import text

from app.db import path_repo, progress_repo, repo
from app.db.session import SessionLocal, engine
from app.settings import get_settings

SAMPLE = UUID("b03300fa-df93-4e8b-ae31-86a673012a23")
failures: list[str] = []


def check(label: str, ok: bool) -> None:
    print(("PASS  " if ok else "FAIL  ") + label)
    if not ok:
        failures.append(label)


async def counts(session) -> tuple[int, int, bool]:
    progress = (await session.execute(text("select count(*) from progress"))).scalar()
    users = (await session.execute(text("select count(*) from auth.users"))).scalar()
    flag = (await session.execute(text("select is_sample from roadmaps where id = cast(:r as uuid)"), {"r": str(SAMPLE)})).scalar()
    return int(progress), int(users), bool(flag)


async def main() -> None:
    owner = get_settings().dev_user_id
    if not owner:
        sys.exit("DEV_USER_ID is not set: it is only used here to find the sample's owner.")
    stranger = str(uuid4())
    async with SessionLocal() as session:
        before = await counts(session)
        concept = UUID(str((await session.execute(text("select id from concepts where roadmap_id = cast(:r as uuid) order by slug limit 1"), {"r": str(SAMPLE)})).scalar()))
        await session.execute(text("insert into auth.users (id, aud, role, email) values (cast(:u as uuid), 'authenticated', 'authenticated', 'ownership-check@invalid.example')"), {"u": stranger})

        print("--- the public sample")
        for who, uid in (("anonymous", None), ("stranger", stranger), ("owner", owner)):
            access = await repo.roadmap_access(session, SAMPLE, uid)
            view = await repo.load_roadmap(session, SAMPLE, uid)
            path = await path_repo.load_path(session, SAMPLE, uid)
            check(f"{who}: can read the sample (access={access}, view={view is not None}, path={path is not None})", access is not None and access.is_sample and view is not None and path is not None)
            check(f"{who}: sees is_sample=true and NO learner profile", view.is_sample is True and view.learner_profile is None)
            check(f"{who}: is_owner is {uid == owner}", access.is_owner is (uid == owner))
        anon_view = await repo.load_roadmap(session, SAMPLE, None)
        check("anonymous: progress is 0 done", anon_view.progress.done == 0 and anon_view.progress.total > 0)
        check("nobody lists the sample in My roadmaps (owner)", all(r.id != SAMPLE for r in await progress_repo.list_roadmaps(session, owner)))
        check("a missing roadmap has no access", await repo.roadmap_access(session, uuid4(), owner) is None)

        owner_rows = (await session.execute(text("select count(*) from progress where user_id = cast(:u as uuid)"), {"u": owner})).scalar()
        saved = await progress_repo.set_done(session, SAMPLE, concept, stranger, True)
        mine = (await session.execute(text("select count(*) from progress where user_id = cast(:u as uuid) and concept_id = cast(:c as uuid) and status = 'done'"), {"u": stranger, "c": str(concept)})).scalar()
        owner_rows_after = (await session.execute(text("select count(*) from progress where user_id = cast(:u as uuid)"), {"u": owner})).scalar()
        check("stranger ticks a sample concept: saved, stored under the stranger's own id", saved is not None and mine == 1 and owner_rows == owner_rows_after)
        owner_done_before = (await repo.load_roadmap(session, SAMPLE, owner)).progress.done
        check("the stranger sees only their own 1 tick; the owner's progress is untouched", (await repo.load_roadmap(session, SAMPLE, stranger)).progress.done == 1
              and (await repo.load_roadmap(session, SAMPLE, owner)).progress.done == owner_done_before)

        print("--- the same roadmap made PRIVATE (inside this transaction only)")
        await session.execute(text("update roadmaps set is_sample = false where id = cast(:r as uuid)"), {"r": str(SAMPLE)})
        for who, uid in (("anonymous", None), ("stranger", stranger)):
            check(f"{who}: no access, no roadmap, no path, no tick", await repo.roadmap_access(session, SAMPLE, uid) is None
                  and await repo.load_roadmap(session, SAMPLE, uid) is None and await path_repo.load_path(session, SAMPLE, uid) is None
                  and (uid is None or await progress_repo.set_done(session, SAMPLE, concept, uid, True) is None))
        check("stranger's list is empty", await progress_repo.list_roadmaps(session, stranger) == [])
        access = await repo.roadmap_access(session, SAMPLE, owner)
        view = await repo.load_roadmap(session, SAMPLE, owner)
        check("owner: access, full roadmap and path", access is not None and access.is_owner and not access.is_sample and view is not None and not view.is_sample
              and await path_repo.load_path(session, SAMPLE, owner) is not None)
        check("owner: it is listed in My roadmaps again", any(r.id == SAMPLE for r in await progress_repo.list_roadmaps(session, owner)))
        check("owner: can tick", await progress_repo.set_done(session, SAMPLE, concept, owner, True) is not None)
        await session.rollback()

    async with SessionLocal() as session:
        after = await counts(session)
    check(f"after the rollback nothing changed (progress rows, auth users, sample flag): {before} -> {after}", before == after and after[2] is True)
    await engine.dispose()
    print("\nALL CHECKS PASSED" if not failures else f"\n{len(failures)} CHECK(S) FAILED")
    sys.exit(1 if failures else 0)


asyncio.run(main())
