"""
run_migration.py - apply one SQL migration file to the Supabase database, after showing it.

Why this file exists:
- Migrations used to be pasted into the Supabase SQL editor by hand. This does
  the same thing from the terminal, but first prints the exact SQL and asks you to confirm.
- It connects with DATABASE_URL from backend/.env (the same setting the server uses). The URL
  is never printed, and is masked if a database error happens to contain it.

Run from backend/ with the venv active:
    python -m scripts.run_migration 003            (or the full file name)
    python -m scripts.run_migration 003 --yes      (skip the question: only when you already
                                                    approved this exact file)

Things to know:
- Nothing records which migrations already ran. 001 and 002 have run; do NOT run them again.
  A migration that is not safe to repeat (like adding a column) fails harmlessly if repeated,
  because each file wraps its work in begin/commit and Postgres rolls the whole thing back.
- Only files inside backend/migrations/ can be applied (a number or a name, never a path).
"""
import asyncio
import sys
from pathlib import Path

import asyncpg

from app.settings import get_settings

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def find_migration(name: str) -> Path:
    """'003' or '003_learner_profile_json.sql' -> the file in migrations/ (exactly one match)."""
    if "/" in name or "\\" in name or ".." in name:
        raise SystemExit("Give a migration number or file name, not a path.")
    matches = sorted(MIGRATIONS.glob(f"{name}*.sql" if not name.endswith(".sql") else name))
    if len(matches) != 1:
        raise SystemExit(f"Expected exactly one migration matching '{name}' in migrations/, found {len(matches)}.")
    return matches[0]


def database_url() -> str:
    """The server's DATABASE_URL, in the plain form asyncpg understands."""
    return get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def connect() -> asyncpg.Connection:
    return await asyncpg.connect(database_url())


async def apply(path: Path) -> None:
    sql = path.read_text(encoding="utf-8")
    conn = await connect()
    try:
        await conn.execute(sql)   # no arguments = simple protocol, which allows several statements
    finally:
        await conn.close()


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        raise SystemExit("Usage: python -m scripts.run_migration NUMBER_OR_FILE [--yes]")
    path = find_migration(args[0])

    print(f"----- {path.name} -----")
    print(path.read_text(encoding="utf-8"))
    print("-----------------------")
    if "--yes" not in sys.argv:
        if input("Apply this to the database? Type yes> ").strip().lower() != "yes":
            raise SystemExit("Not applied.")
    try:
        asyncio.run(apply(path))
    except Exception as exc:
        message = str(exc).replace(database_url(), "***")
        raise SystemExit(f"FAILED ({type(exc).__name__}): {message}\nThe migration was rolled back.") from None
    print(f"Applied {path.name}.")


if __name__ == "__main__":
    main()
