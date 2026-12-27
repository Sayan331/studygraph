"""
preview_public.py - saves what a signed-out visitor WOULD be sent for a curated roadmap, without making it public.

Why this file exists: before publishing, the owner wants to see the public pages with the real content, and to know that nothing about their
account is in what the server sends. Publishing to find out would be too late.
- Inside one transaction that is always rolled back, it makes a TEMPORARY copy of the one roadmap row and flags only that copy as public.
  Postgres looks in temporary tables first, so the app reads the copy; the live row is never written and nobody else can see the copy.
- It asks the real app (no login token) for the overview and every stage, and saves the answers under the private roadmap folder
  (screens-public/data/), never in this repo. The browser test tests/shots/14-public.spec.ts can draw them.
- It fails if any answer holds the owner's account id or email, or a field that names an account.
No model call, no quota. Run from backend/:  python -m scripts.preview_public ROADMAP_ID
"""
import asyncio
import json
import sys
import time
from uuid import UUID

import httpx
from sqlalchemy import text

from app.api import deps
from app.db.session import engine, get_session
from app.main import app
from scripts.import_roadmap import ROADMAP_DIR
from scripts.rollback_only import rollback_only

PRIVATE_WORDS = ("user", "email", "owner", "account")


def private_keys(value) -> set[str]:
    """Field names anywhere in an answer that name an account. Texts are not searched: a lesson may well be about email."""
    if isinstance(value, dict):
        found = {k for k in value if any(word in k.lower() for word in PRIVATE_WORDS)}
        return found.union(*(private_keys(v) for v in value.values()))
    return set().union(*(private_keys(v) for v in value)) if isinstance(value, list) else set()


async def main(argv: list[str]) -> int:
    try:
        roadmap_id = str(UUID(argv[0])) if len(argv) == 1 else ""
    except ValueError:
        roadmap_id = ""
    if not roadmap_id:
        print("Usage: python -m scripts.preview_public ROADMAP_ID")
        return 2
    folder = ROADMAP_DIR / "screens-public" / "data"
    problems: list[str] = []
    async with rollback_only(engine) as factory:
        async with factory() as session:
            await session.execute(text("create temporary table roadmaps (like public.roadmaps including all) on commit drop"))
            await session.execute(text("""insert into pg_temp.roadmaps select * from public.roadmaps
                                          where id = cast(:r as uuid) and origin = 'curated'"""), {"r": roadmap_id})
            where = (await session.execute(text("select n.nspname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                                                "where c.oid = to_regclass('roadmaps')"))).scalar()
            if not str(where).startswith("pg_temp"):
                raise SystemExit("Refusing to run: 'roadmaps' does not point at the temporary copy.")
            owner = (await session.execute(text("update roadmaps set is_sample = true returning user_id"))).scalar()
            if owner is None:
                print(f"There is no curated roadmap with the id {roadmap_id}.")
                return 2
            email = (await session.execute(text("select email from auth.users where id = cast(:u as uuid)"), {"u": str(owner)})).scalar()
            await session.commit()                                                    # releases a savepoint only

        async def sandbox_session():
            async with factory() as session:
                yield session

        async def nobody():
            return None                                                               # signed out, whatever .env says about the dev bypass

        app.dependency_overrides[get_session] = sandbox_session
        app.dependency_overrides[deps.optional_auth_user] = nobody
        answers: dict[str, str] = {}
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://preview") as client:
                async def ask(path: str) -> dict:
                    started = time.perf_counter()
                    response = await client.get(path)
                    response.raise_for_status()
                    name = "overview" if path.endswith("/stages") else f"stage-{path.rsplit('/', 1)[1]}"
                    answers[name] = response.text
                    print(f"  {name}: {len(response.content) / 1024:.0f} KB, {time.perf_counter() - started:.1f} s")
                    return response.json()

                overview = await ask(f"/roadmaps/{roadmap_id}/stages")
                for stage in overview["stages"]:
                    await ask(f"/roadmaps/{roadmap_id}/stages/{stage['id']}")
        finally:
            app.dependency_overrides.clear()

        for name, body in answers.items():
            lower = body.lower()
            if str(owner).lower() in lower:
                problems.append(f"{name}: holds the owner's account id")
            if email and email.lower() in lower:
                problems.append(f"{name}: holds the owner's email address")
            if private_keys(json.loads(body)):
                problems.append(f"{name}: has fields that name an account: {sorted(private_keys(json.loads(body)))}")

    async with engine.connect() as conn:
        live = (await conn.execute(text("select is_sample from public.roadmaps where id = cast(:r as uuid)"), {"r": roadmap_id})).scalar()
    await engine.dispose()
    folder.mkdir(parents=True, exist_ok=True)
    for name, body in answers.items():
        (folder / f"{name}.json").write_text(body, encoding="utf-8")
    print(f"Saved {len(answers)} answers to {folder}")
    print(f"The live roadmap is {'PUBLIC' if live else 'still private'}.")
    print("\n".join(problems) if problems else "No account id, email address or account field in any answer.")
    return 1 if problems else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(asyncio.run(main(sys.argv[1:])))
