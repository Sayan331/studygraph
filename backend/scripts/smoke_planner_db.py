"""
smoke_planner_db.py - the SQL that saves module details during planning, against the real database, inside a transaction that is rolled back.

Why: the unit tests use a fake database, so only this shows that the merge into `roadmaps.outline` is valid SQL and that a retry reads it back.
No outside calls, no quota. Exit 1 if a check fails.  Run: python -m scripts.smoke_planner_db
"""
import asyncio
import sys

from app.db import repo
from app.db.session import SessionLocal
from app.schemas.graph import ConceptDetail, ConceptOutline, Module, OutlineConcept
from app.schemas.profile import Intake
from app.settings import get_settings


def _detail(slug: str) -> ConceptDetail:
    return ConceptDetail(slug=slug, description=f"about {slug}", why_it_matters="w", relates_to_summary="r")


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
        finally:
            await session.rollback()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
