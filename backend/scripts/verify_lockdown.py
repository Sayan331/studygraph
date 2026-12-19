"""
verify_lockdown.py - read-only proof that migration 010 did what it says, and that the backend's own database role still works.

Why this file exists: a security migration is only done when it is MEASURED. Run `snapshot` BEFORE applying 010 (it records the privileges of every
schema except `public`), then `verify` AFTER. `verify` checks:
  1. anon and authenticated hold NO privilege on any table or sequence in `public` (expect 0 rows);
  2. the default privileges the postgres role gives to NEW tables, sequences and functions in `public` no longer include anon, authenticated or PUBLIC;
  3. no function in `public` is executable by PUBLIC, anon or authenticated;
  4. RLS is still on for every table and the policies are unchanged (count);
  5. every other schema (auth, storage, extensions, ...) has exactly the same privileges as in the snapshot: 010 must not touch them;
  6. the backend's own role (the one DATABASE_URL uses) still reads all tables, writes, and fires the `updated_at` trigger (the trigger function lost
     PUBLIC execute; this proves that did not break it). The write happens inside a transaction that is always rolled back.
No quota is used and nothing is changed. Run from backend/:  python -m scripts.verify_lockdown snapshot   |   python -m scripts.verify_lockdown verify
"""
import asyncio
import hashlib
import json
import sys
from pathlib import Path

from sqlalchemy import text

from app.db import progress_repo
from app.db.session import SessionLocal, engine
from app.settings import get_settings

SNAPSHOT = Path(__file__).parent / "output" / "grants_snapshot_before_010.json"
SAMPLE = "b03300fa-df93-4e8b-ae31-86a673012a23"

OTHER_SCHEMAS_SQL = """
select 'schema:' || n.nspname as k, coalesce(n.nspacl::text, '') as v from pg_namespace n where n.nspname <> 'public' and n.nspname not like 'pg_%temp%' and n.nspname not like 'pg_toast%'
union all
select 'object:' || n.nspname || '.' || c.relname || ':' || c.relkind::text, coalesce(c.relacl::text, '') from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where n.nspname <> 'public' and n.nspname not like 'pg_toast%' and n.nspname not like 'pg_%temp%' and c.relkind in ('r','p','v','m','S')
union all
select 'function:' || n.nspname || '.' || p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')', coalesce(p.proacl::text, '') from pg_proc p join pg_namespace n on n.oid = p.pronamespace
  where n.nspname <> 'public' and n.nspname not like 'pg_toast%'
union all
select 'default_acl:' || pg_get_userbyid(d.defaclrole) || ':' || coalesce(n.nspname, '*') || ':' || d.defaclobjtype::text, d.defaclacl::text
  from pg_default_acl d left join pg_namespace n on n.oid = d.defaclnamespace where coalesce(n.nspname, '*') <> 'public'
order by 1
"""


async def other_schemas(session) -> dict[str, str]:
    return {r[0]: r[1] for r in (await session.execute(text(OTHER_SCHEMAS_SQL))).all()}


def fingerprint(d: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16]


async def snapshot() -> None:
    async with SessionLocal() as session:
        data = await other_schemas(session)
    SNAPSHOT.parent.mkdir(exist_ok=True)
    SNAPSHOT.write_text(json.dumps(data, sort_keys=True, indent=1), encoding="utf-8")
    print(f"snapshot of {len(data)} privilege entries outside `public` saved (fingerprint {fingerprint(data)})")
    await engine.dispose()


def check(label: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}{(' - ' + detail) if detail else ''}")
    return ok


async def verify() -> int:
    results: list[bool] = []
    async with SessionLocal() as session:
        q = lambda sql, p=None: session.execute(text(sql), p or {})
        print("1. browser-facing roles on `public` tables and sequences")
        grants = (await q("select table_name, grantee, privilege_type from information_schema.role_table_grants where table_schema = 'public' and grantee in ('anon', 'authenticated')")).all()
        seq = (await q("select c.relname, c.relacl::text from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relkind = 'S'")).all()
        seq_bad = [r for r in seq if r[1] and ("anon=" in r[1] or "authenticated=" in r[1])]
        results.append(check("anon/authenticated table privileges", len(grants) == 0, f"{len(grants)} rows" + (f": {[tuple(g) for g in grants[:3]]}" if grants else "")))
        results.append(check("anon/authenticated sequence privileges", not seq_bad, f"{len(seq_bad)} sequences"))

        print("2. default privileges for NEW objects created by postgres in `public`")
        acls = (await q("select d.defaclobjtype::text, d.defaclacl::text from pg_default_acl d join pg_namespace n on n.oid = d.defaclnamespace where n.nspname = 'public' and pg_get_userbyid(d.defaclrole) = 'postgres'")).all()
        for kind, acl in acls:
            bad = [e for e in acl.strip("{}").split(",") if e.startswith(("anon=", "authenticated=", "="))]
            results.append(check(f"default ACL for object type '{kind}'", not bad, acl if bad else "no anon/authenticated/PUBLIC entry"))
        print(f"  (default ACL entries found for object types: {sorted(a[0] for a in acls)})")

        print("3. functions in `public`")
        funcs = (await q("select p.proname, p.proacl::text from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public'")).all()
        for name, acl in funcs:
            exec_all = acl is None or any(e.startswith(("=", "anon=", "authenticated=")) for e in acl.strip("{}").split(","))
            results.append(check(f"{name}() not executable by PUBLIC/anon/authenticated", not exec_all, f"acl={acl}"))

        print("4. row level security")
        rls_off = (await q("select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relkind in ('r','p') and not c.relrowsecurity")).all()
        policies = (await q("select count(*) from pg_policies where schemaname = 'public'")).scalar()
        results.append(check("RLS enabled on every table", not rls_off, f"{[r[0] for r in rls_off]}" if rls_off else ""))
        results.append(check("policies unchanged", policies == 13, f"{policies} policies (expected 13)"))

        print("5. other Supabase schemas untouched")
        now = await other_schemas(session)
        if SNAPSHOT.exists():
            before = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
            changed = sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))
            results.append(check("privileges outside `public` identical to the snapshot taken before 010", not changed,
                                 f"{len(now)} entries, fingerprint {fingerprint(now)}" if not changed else f"CHANGED: {changed[:5]}"))
        else:
            results.append(check("snapshot exists (run `snapshot` before applying 010)", False))

        print("6. the backend's own role still works")
        role = (await q("select current_user")).scalar()
        tables = [r[0] for r in (await q("select tablename from pg_tables where schemaname = 'public' order by 1")).all()]
        failed = []
        for t in tables:
            try:
                await q(f'select count(*) from public."{t}"')
            except Exception as e:                                   # noqa: BLE001 - report which table failed
                failed.append((t, str(e)[:80]))
                await session.rollback()
        results.append(check(f"role '{role}' reads all {len(tables)} tables", not failed, str(failed) if failed else ""))
        user = get_settings().dev_user_id
        concept = (await q("select c.id::text from concepts c where c.roadmap_id = cast(:r as uuid) order by c.slug limit 1", {"r": SAMPLE})).scalar()
        import uuid
        saved = await progress_repo.set_done(session, uuid.UUID(SAMPLE), uuid.UUID(concept), user, True)
        # The trigger rewrites updated_at to now() on every UPDATE. So: write an old timestamp explicitly; if the trigger still fires the stored value
        # is today's, if it were broken it would stay 1970. (now() is constant inside one transaction, so comparing two "now" values would prove nothing.)
        await q("update progress set updated_at = timestamp with time zone 'epoch' where user_id = cast(:u as uuid) and concept_id = cast(:c as uuid)", {"u": user, "c": concept})
        after_ts = (await q("select updated_at from progress where user_id = cast(:u as uuid) and concept_id = cast(:c as uuid)", {"u": user, "c": concept})).scalar()
        results.append(check("role can insert/update (progress upsert)", saved is not None and saved.done is True))
        results.append(check("updated_at trigger still fires (set_updated_at executable by its owner)", after_ts is not None and after_ts.year >= 2026, f"updated_at after writing 1970 explicitly: {after_ts}"))
        await session.rollback()
    async with SessionLocal() as session:
        n = (await session.execute(text("select count(*) from progress"))).scalar()
        print(f"  (rolled back: progress rows now {n})")
    await engine.dispose()
    print("\nALL CHECKS PASSED" if all(results) else "\nSOME CHECKS FAILED")
    return 0 if all(results) else 1


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "snapshot":
        asyncio.run(snapshot())
    elif mode == "verify":
        sys.exit(asyncio.run(verify()))
    else:
        print(__doc__)
