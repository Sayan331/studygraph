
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
        await conn.execute(sql)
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
