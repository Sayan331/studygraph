import asyncio
import os
import re
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import asyncpg

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
DEFAULT_BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")

STAND_IN = """
create schema auth;
create table auth.users (id uuid primary key, email text);
create function auth.uid() returns uuid language sql stable as 'select null::uuid';
create schema extensions;
create domain extensions.vector as text;
"""


def pg_bin() -> Path | None:
    named = os.environ.get("PG_BIN")
    if named:
        return Path(named)
    found = shutil.which("initdb")
    if found:
        return Path(found).parent
    return DEFAULT_BIN if DEFAULT_BIN.is_dir() else None


def without_pgvector(sql: str) -> str:
    sql = sql.replace("create extension if not exists vector with schema extensions;", "")
    sql = sql.replace("extensions.vector(384)", "extensions.vector")
    return re.sub(r"create index transcript_chunks_embedding_idx[^;]*;", "", sql)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def apply_migrations(port: int, database: str, skip: tuple[str, ...] = ()) -> None:
    conn = await asyncpg.connect(host="127.0.0.1", port=port, user="postgres", database=database, ssl=False)
    try:
        await conn.execute(STAND_IN)
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name[:3] not in skip:
                await conn.execute(without_pgvector(path.read_text(encoding="utf-8")))
    finally:
        await conn.close()


async def _create(port: int, database: str, template: str = "template1") -> None:
    conn = await asyncpg.connect(host="127.0.0.1", port=port, user="postgres", database="postgres", ssl=False)
    try:
        await conn.execute(f'create database "{database}" template "{template}"')
    finally:
        await conn.close()


class Cluster:
    def __init__(self, port: int) -> None:
        self.port = port
        self.made = 0
        self.templates: dict[tuple[str, ...], str] = {}

    def database(self, skip: tuple[str, ...] = ()) -> str:
        if skip not in self.templates:
            template = f"migrated_{len(self.templates)}"
            asyncio.run(_create(self.port, template))
            asyncio.run(apply_migrations(self.port, template, skip))
            self.templates[skip] = template
        self.made += 1
        name = f"test_{self.made}"
        asyncio.run(_create(self.port, name, self.templates[skip]))
        return f"postgresql+asyncpg://postgres@127.0.0.1:{self.port}/{name}"


@contextmanager
def throwaway_cluster() -> Iterator[Cluster]:
    binaries = pg_bin()
    if binaries is None:
        raise RuntimeError("PostgreSQL was not found. Set PG_BIN to its bin folder.")
    work = Path(tempfile.mkdtemp(prefix="studygraph-testdb-"))
    port = free_port()

    def tool(name: str, *args: str) -> None:
        subprocess.run([str(binaries / name), *args], check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)

    tool("initdb", "-D", str(work / "data"), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C")
    tool("pg_ctl", "-D", str(work / "data"), "-l", str(work / "server.log"), "-o", f"-p {port} -c listen_addresses=127.0.0.1",
         "-w", "start")
    try:
        asyncio.run(_roles(port))
        yield Cluster(port)
    finally:
        tool("pg_ctl", "-D", str(work / "data"), "-m", "immediate", "-w", "stop")
        shutil.rmtree(work, ignore_errors=True)


async def _roles(port: int) -> None:
    conn = await asyncpg.connect(host="127.0.0.1", port=port, user="postgres", database="postgres", ssl=False)
    try:
        await conn.execute("create role anon nologin; create role authenticated nologin;")
    finally:
        await conn.close()
