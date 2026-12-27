"""
smoke_erase_db.py - deleting, proven on the real database server, on COPIES of the tables, and rolled back.

Why this file exists: the unit tests cannot show that the delete leaves no word behind in any table, that the limits count the same afterwards, or
that the database really refuses a late write. This does, without applying migration 014 and without touching a live row:
- Inside one transaction that is always rolled back, it makes TEMPORARY copies of the tables. Postgres looks in temporary tables first, so the
  app's own SQL uses the copies. The live tables are only read from, and never locked against the site.
- The copies are made as the tables were before 014; then 014's real SQL runs on them, and at the end its real undo.
- Everything in the copies is made up. Each roadmap's text carries its own marker word, so what is left of it can be searched for in every table.
Not covered here: two requests at the very same moment (temporary tables belong to one connection).
No quota is used. Run from backend/:  python -m scripts.smoke_erase_db   (exit 1 if a check fails)
"""
import asyncio
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text

from app.db import erase_repo, path_repo, progress_repo, quota_repo, repo
from app.db.session import engine
from app.schemas.graph import ConceptDetail, ConceptOutline
from app.schemas.profile import LearnerProfile
from scripts.rollback_only import rollback_only
from scripts.smoke_curated_db import CASCADES, check, FAILURES

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "014_m10_storage_and_delete.sql"
OLD_TABLES = ("roadmaps", "modules", "concepts", "concept_edges", "path_steps", "progress", "learner_profiles", "jobs", "concept_candidates",
              "roadmap_versions", "market_snapshots", "segment_judgements", "profiles", "usage_counters")
NEW_TABLES = ("roadmap_stages", "projects", "project_questions")
STUCK = 30                                                                    # minutes without a sign of life


def statements(sql: str) -> list[str]:
    """The SQL's statements for the temporary copies: no comments, no begin/commit, `public.` pointed at the temporary schema (the updated_at
    helper stays the real one), and no link to the accounts table (a temporary table may not point at a permanent one)."""
    code = "\n".join(re.sub(r"--.*", "", line) for line in sql.splitlines())
    code = re.sub(r"public\.(?!set_updated_at)(?=\w)", "pg_temp.", code).replace("references auth.users(id) on delete cascade", "")
    parts, current, quoted = [], "", False
    for piece in re.split(r"(\$\$|;)", code):
        if piece == "$$":
            quoted = not quoted                                                # a ; inside a function body does not end the statement
        if piece == ";" and not quoted:
            parts.append(current)
            current = ""
        else:
            current += piece
    return [s.strip() for s in [*parts, current] if s.strip() and s.strip() not in ("begin", "commit")]


def undo_statements(sql: str) -> list[str]:
    block = sql[sql.index("--   begin;"):sql.index("--   commit;")]
    return statements("\n".join(line.removeprefix("--") for line in block.splitlines()))


async def scalar(session, sql: str, **params):
    return (await session.execute(text(sql), params)).scalar()


async def columns(session) -> set[str]:
    rows = await session.execute(text("""select c.relname || '.' || a.attname from pg_attribute a join pg_class c on c.oid = a.attrelid
                                         join pg_namespace n on n.oid = c.relnamespace
                                         where n.nspname like 'pg_temp%' and c.relkind = 'r' and a.attnum > 0 and not a.attisdropped"""))
    return {r[0] for r in rows}


async def make_copies(session, sql: str) -> set[str]:
    """Temporary copies of the tables as they were before 014, then 014 on them. Returns the columns they had before it."""
    for table in OLD_TABLES:
        await session.execute(text(f"create temporary table {table} (like public.{table} including all) on commit drop"))
    # If 014 has been applied to the live database by now, take its additions off the copies first, so it can run on them again.
    await session.execute(text("alter table pg_temp.roadmaps drop column if exists erased_at cascade, drop column if exists analysis cascade"))
    await session.execute(text("alter table pg_temp.concepts drop column if exists seen_in"))
    cascades = [*CASCADES, ("concept_candidates", "concept_id", "concepts"), ("roadmap_versions", "roadmap_id", "roadmaps")]
    for table, column, parent in cascades:
        await session.execute(text(f"alter table pg_temp.{table} add foreign key ({column}) references pg_temp.{parent}(id) on delete cascade"))
    for table in ("roadmaps", "jobs", "progress"):                             # LIKE does not copy triggers, and the limits read updated_at
        await session.execute(text(f"create trigger {table}_updated before update on pg_temp.{table} for each row execute function public.set_updated_at()"))
    before = await columns(session)
    for statement in statements(sql):
        await session.execute(text(statement))
    return before


async def seed(session, user: str, mark: str, *, status: str = "ready", sample: bool = False, curated: bool = False, modules: bool = True,
               topics: list[str] | None = None) -> str:
    """One made-up roadmap with `mark` in every text column of every table that can hold its content."""
    rid, m = str(uuid4()), f"{mark} text"
    j = json.dumps({"k": m})
    listed = json.dumps([{"k": m, "minutes": 5}])                                             # segments, interview questions and practice items are lists
    topics = topics or [f"{mark} topic"]
    await session.execute(
        text("""insert into roadmaps (id, user_id, title, topics, status, preferred_channels, intake, outline, plan, review, analysis, is_sample, origin)
                values (cast(:r as uuid), cast(:u as uuid), :m, cast(:t as text[]), :s, cast(:c as text[]), cast(:j as jsonb), cast(:j as jsonb),
                        cast(:j as jsonb), cast(:j as jsonb), cast(:j as jsonb), :sample, :origin)"""),
        {"r": rid, "u": user, "m": m, "t": topics, "s": status, "c": [m], "j": j, "sample": sample, "origin": "curated" if curated else "generated"})
    await session.execute(text("insert into learner_profiles (user_id, roadmap_id, profile) values (cast(:u as uuid), cast(:r as uuid), cast(:j as jsonb))"),
                          {"u": user, "r": rid, "j": j})
    await session.execute(text("insert into roadmap_versions (roadmap_id, version, file) values (cast(:r as uuid), 1, cast(:j as jsonb))"), {"r": rid, "j": j})
    await session.execute(text("insert into market_snapshots (domain, weights, sources) values (:d, cast(:j as jsonb), cast(:j as jsonb))"),
                          {"d": ", ".join(topics), "j": j})
    counts = json.dumps({"transcripts_fetched": 2, "credits_used": 3, "web_credits_used": 1, "youtube_searches": 1, "module_id": str(uuid4()),
                         "rating_module:x": {"note": m}, "failed_by_reason": {m: 1}})
    for kind in ("generate", "fill_gaps"):
        await session.execute(
            text("""insert into jobs (roadmap_id, user_id, kind, status, stage, counts, error)
                    values (cast(:r as uuid), cast(:u as uuid), :k, 'failed', :m, cast(:c as jsonb), :e)"""),
            {"r": rid, "u": user, "k": kind, "m": m, "c": counts, "e": f"deadline: {m}"})
    if not modules:
        return rid
    module = await scalar(session, "insert into modules (roadmap_id, title, position) values (cast(:r as uuid), :m, 1) returning id", r=rid, m=m)
    ids = []
    for slug, title in (("a", f"{mark} concept"), ("b", "A name two roadmaps share")):
        ids.append(str(await scalar(session, """insert into concepts (roadmap_id, module_id, slug, title, level, description, why_it_matters,
                                                   relates_to_summary, key_terms, interview_questions, practice, seen_in)
                                                values (cast(:r as uuid), cast(:mod as uuid), :slug, :title, 'core', :m, :m, :m, cast(:terms as text[]),
                                                        cast(:l as jsonb), cast(:l as jsonb), cast(:l as jsonb)) returning id""",
                             r=rid, mod=str(module), slug=slug, title=title, m=m, terms=[m], l=listed)))
    a, b = ids
    params = {"r": rid, "u": user, "a": a, "b": b, "m": m, "j": j, "l": listed, "mod": str(module)}
    for sql in (
        "insert into concept_edges (roadmap_id, source_id, target_id, kind) values (cast(:r as uuid), cast(:a as uuid), cast(:b as uuid), 'prerequisite')",
        """insert into path_steps (roadmap_id, position, concept_id, segments, chosen_segments, why_next, time_parts)
           values (cast(:r as uuid), 1, cast(:a as uuid), cast(:l as jsonb), cast(:l as jsonb), :m, cast(:j as jsonb))""",
        """insert into concept_candidates (roadmap_id, concept_id, resource_id, score, signals)
           values (cast(:r as uuid), cast(:a as uuid), gen_random_uuid(), 1, cast(:j as jsonb))""",
        "insert into progress (user_id, roadmap_id, concept_id, status) values (cast(:u as uuid), cast(:r as uuid), cast(:a as uuid), 'done')",
        "insert into roadmap_stages (roadmap_id, slug, title, position, reason, plan) values (cast(:r as uuid), 's1', :m, 1, :m, cast(:j as jsonb))",
    ):
        await session.execute(text(sql), {k: v for k, v in params.items() if f":{k}" in sql})
    project = str(await scalar(session, """insert into projects (roadmap_id, user_id, kind, name, repo_url, my_part, answers, findings)
                                           values (cast(:r as uuid), cast(:u as uuid), 'repo', :m, :m, :m, cast(:j as jsonb), cast(:j as jsonb)) returning id""",
                               r=rid, u=user, m=m, j=j))
    await session.execute(
        text("""insert into project_questions (roadmap_id, project_id, chain, position, question, answer, checks, mistake, links, my_reason)
                values (cast(:r as uuid), cast(:p as uuid), :m, 1, :m, :m, :m, :m, cast(:j as jsonb), :m)"""), {"r": rid, "p": project, "m": m, "j": j})
    for name in (f"{mark} concept", "A name two roadmaps share"):
        await session.execute(
            text("""insert into segment_judgements (concept_key, chunk_id, coverage, depth, clarity, evidence, model)
                    values (:k, :c, 2, 'working', 2, 'about the video', 'm') on conflict (concept_key, chunk_id) do nothing"""),
            {"k": erase_repo.title_key(name), "c": abs(hash(name)) % 10**9})
    return rid


async def left_of(session, mark: str) -> dict[str, int]:
    """{table: rows that still contain the marker word}, over every copy."""
    found = {}
    for table in (*OLD_TABLES, *NEW_TABLES):
        n = await scalar(session, f"select count(*) from {table} x where x::text ilike :m", m=f"%{mark}%")
        if n:
            found[table] = int(n)
    return found


async def snapshot(session, only: str | None = None) -> dict[str, list[str]]:
    """Every row of every copy as text; with `only`, the rows of one roadmap."""
    out = {}
    for table in (*OLD_TABLES, *NEW_TABLES):
        if only and table in ("market_snapshots", "segment_judgements", "profiles", "usage_counters"):
            continue
        where = "" if not only else (" where x.id = cast(:r as uuid)" if table == "roadmaps" else " where x.roadmap_id = cast(:r as uuid)")
        rows = await session.execute(text(f"select x::text from {table} x{where} order by 1"), {"r": only} if only else {})
        out[table] = [r[0] for r in rows]
    return out


async def refused(factory, work) -> bool:
    """True if the database refused the write because the roadmap was deleted."""
    try:
        async with factory() as session, session.begin():
            await work(session)
    except Exception as exc:
        return "content was deleted" in str(exc)
    return False


async def delete(factory, work) -> int | str:
    """As the route does it: one transaction. Returns how many roadmaps were emptied, or the refusal's status."""
    try:
        async with factory() as session, session.begin():
            return await work(session)
    except erase_repo.Refused as exc:
        return str(exc.status)


async def usage(factory, user: str):
    async with factory() as session:
        start = datetime.now(timezone.utc) - timedelta(days=30)
        return await quota_repo.usage_of(session, user, start, STUCK)


async def one_roadmap(factory, owner: str, stranger: str, ids: dict[str, str]) -> None:
    print("\n-- delete one roadmap's content")
    a = UUID(ids["full"])
    async with factory() as session:
        before = await snapshot(session)
        # concept_edges and progress hold only ids, so no marker word can be in them; their rows are counted instead
        texts = {*OLD_TABLES, *NEW_TABLES} - {"concept_edges", "progress", "profiles", "usage_counters"}
        check("the made-up roadmap's words are in every table that holds text", set(await left_of(session, "alpha")) == texts, await left_of(session, "alpha"))
        had = [len(before_one) for before_one in (await snapshot(session, only=ids["full"])).values()]
        check("and it has a row in every table that belongs to a roadmap", all(had), had)
    for label, who, road, status in (("a stranger cannot delete another's roadmap (404)", stranger, a, "404"),
                                     ("nor the public curated one (403)", stranger, UUID(ids["curated"]), "403"),
                                     ("the owner cannot delete the public curated roadmap (403)", owner, UUID(ids["curated"]), "403"),
                                     ("nor the public sample (403)", owner, UUID(ids["sample"]), "403")):
        check(label, await delete(factory, lambda s: erase_repo.erase_roadmap(s, who, road, STUCK)) == status)
    nobody = str(uuid4())
    check("delete everything by someone with nothing stored empties nothing", await delete(factory, lambda s: erase_repo.erase_everything(s, nobody, STUCK)) == 0)
    async with factory() as session:
        after = await snapshot(session)
    check("after all of that not one row has changed", after == before, [t for t in before if before[t] != after[t]])

    was = await usage(factory, owner)
    async with factory() as session:
        credits = await quota_repo.roadmap_credits(session, ids["full"])
    check("the limits count something before the delete", (was.roadmaps_today, was.generates_today, was.jobs_today, was.credits_this_cycle) > (0, 0, 0, 0), was)
    check("the owner deletes it", await delete(factory, lambda s: erase_repo.erase_roadmap(s, owner, a, STUCK)) == 1)
    async with factory() as session:
        check("no word of it is left in any table", await left_of(session, "alpha") == {}, await left_of(session, "alpha"))
        row = (await session.execute(text("select title, topics, status, erased_at is not null as gone, created_at from roadmaps where id = cast(:r as uuid)"),
                                     {"r": ids["full"]})).mappings().one()
        jobs = (await session.execute(text("select kind, status, stage, error, counts from jobs where roadmap_id = cast(:r as uuid) order by kind"),
                                      {"r": ids["full"]})).mappings().all()
        check("the roadmap row is kept, empty, with its date", (row["title"], row["topics"], row["gone"], row["created_at"] is not None) == ("", [], True, True), dict(row))
        check("its job rows are kept with numbers only", [(x["kind"], x["status"], x["stage"], x["error"]) for x in jobs]
              == [("fill_gaps", "failed", None, "deadline: removed"), ("generate", "failed", None, "deadline: removed")]
              and all(sorted((json.loads(x["counts"]) if isinstance(x["counts"], str) else x["counts"])) ==
                      ["credits_used", "transcripts_fetched", "web_credits_used", "youtube_searches"] for x in jobs), jobs)
        check("its credits still count", await quota_repo.roadmap_credits(session, ids["full"]) == credits, credits)
        check("the rating of the name another roadmap also has is kept, its own is gone",
              await scalar(session, "select count(*) from segment_judgements where concept_key = 'a name two roadmaps share'") == 1
              and await scalar(session, "select count(*) from segment_judgements where concept_key = 'alpha concept'") == 0)
        check("it cannot be opened, listed or retried", await repo.roadmap_access(session, a, owner) is None
              and await repo.load_roadmap(session, a, owner) is None and await path_repo.load_path(session, a, owner) is None
              and await repo.load_resume_state(session, a, owner) is None
              and a not in [r.id for r in await progress_repo.list_roadmaps(session, owner)])
        rows, other_ticks, deleted = await erase_repo.stored(session, owner)
        check("My data no longer lists it, and counts it as deleted", str(a) not in [str(r["id"]) for r in rows] and deleted == 1, (deleted, other_ticks))
    check("the daily and monthly limits count exactly the same afterwards", await usage(factory, owner) == was, (was, await usage(factory, owner)))
    check("deleting it again finds nothing (404)", await delete(factory, lambda s: erase_repo.erase_roadmap(s, owner, a, STUCK)) == "404")


async def late_writes(factory, owner: str, ids: dict[str, str]) -> None:
    print("\n-- a running job")
    rid = ids["late"]
    road = UUID(rid)
    async with factory() as session, session.begin():
        job = await scalar(session, """insert into jobs (roadmap_id, user_id, kind, status, stage) values
                                       (cast(:r as uuid), cast(:u as uuid), 'run_roadmap', 'running', 'working') returning id""", r=rid, u=owner)
    for label, work in (("delete this roadmap", lambda s: erase_repo.erase_roadmap(s, owner, road, STUCK)),
                        ("delete everything", lambda s: erase_repo.erase_everything(s, owner, STUCK))):
        async with factory() as session:
            before = await snapshot(session)
        check(f"while a job is running, {label} is refused (409)", await delete(factory, work) == "409")
        async with factory() as session:
            check(f"and {label} changed nothing", await snapshot(session) == before)
    async with factory() as session, session.begin():                           # silent for two hours: the server counts it as dead
        await session.execute(text("alter table jobs disable trigger jobs_updated"))
        await session.execute(text("update jobs set updated_at = now() - interval '2 hours' where id = cast(:j as uuid)"), {"j": str(job)})
        await session.execute(text("alter table jobs enable trigger jobs_updated"))
    check("a job that has been silent too long does not block", await delete(factory, lambda s: erase_repo.erase_roadmap(s, owner, road, STUCK)) == 1)
    was = await usage(factory, owner)
    check("and it does not count as running afterwards", was.running_jobs == 0, was)

    print("\n-- what that job tries to write afterwards")
    outline = ConceptOutline.model_validate({
        "modules": [{"slug": "m", "title": "bravo module"}],
        "concepts": [{"slug": "c", "title": "bravo concept", "module": "m", "level": "core", "summary": "bravo", "est_minutes": 10, "market_weight": 0.5}],
        "edges": []})
    detail = ConceptDetail(slug="c", description="bravo", why_it_matters="bravo", relates_to_summary="bravo", key_terms=["bravo"], interview_questions=[])
    profile = LearnerProfile(levels=[{"domain": "bravo", "level": "none", "reason": "bravo"}], target_depth="core", feasibility="tight", feasibility_note="bravo")
    writes = {
        "the graph": lambda s: repo._write_graph(s, road, [("m", "bravo")], [{"slug": "c", "title": "bravo", "module": "m", "level": "core",
                                                                             "est_minutes": 5, "market_weight": 0.5}], [], ["c"]),
        "the outline": lambda s: repo.save_outline(s, road, outline),
        "module notes": lambda s: repo.save_details(s, road, {"c": detail}),
        "planner steps": lambda s: repo.merge_plan(s, road, {"planner": "bravo"}),
        "the review": lambda s: repo.save_review(s, rid, json.dumps({"rounds": ["bravo"]})),
        "the status": lambda s: repo.set_roadmap_status(s, road, "ready"),
        "the study profile": lambda s: repo.save_learner_profile(s, road, owner, profile),
        "a new job": lambda s: repo.create_job(s, road, owner),
        "a stage": lambda s: s.execute(text("insert into roadmap_stages (roadmap_id, slug, title, position) values (cast(:r as uuid), 'x', 'bravo', 9)"), {"r": rid}),
        "a project": lambda s: s.execute(text("""insert into projects (roadmap_id, user_id, kind, name) values
                                                 (cast(:r as uuid), cast(:u as uuid), 'repo', 'bravo')"""), {"r": rid, "u": owner}),
    }
    for name, work in writes.items():
        check(f"refused: {name}", await refused(factory, work))
    async with factory() as session, session.begin():                           # a late job's own row: what it spent stays, its words do not
        await repo.update_job(session, job, status="done", stage="bravo", error="internal: bravo",
                              counts={"web_credits_used": 4, "note": "bravo", "modules": 1})
        await quota_repo.record_job_credits(session, str(job), 2, str(uuid4()))       # filed under the module's id, never its name
    async with factory() as session:
        check("still no word of it in any table", await left_of(session, "bravo") == {}, await left_of(session, "bravo"))
        row = (await session.execute(text("select stage, error, counts->>'web_credits_used' as web, counts->>'credits_used' as credits from jobs where id = cast(:j as uuid)"),
                                     {"j": str(job)})).mappings().one()
    check("what the late job spent is still recorded", (row["stage"], row["error"], row["web"], row["credits"]) == (None, "internal: removed", "4", "2"), dict(row))


async def all_or_nothing(factory, owner: str) -> None:
    print("\n-- a delete that fails half way")
    async with factory() as session:
        before = await snapshot(session)
    for where in ("delete from modules", "update jobs set status", "update roadmaps set title", "delete from profiles"):
        try:
            async with factory() as session, session.begin():
                real = session.execute

                async def breaks(statement, *args, **kwargs):
                    if where in str(statement):
                        raise RuntimeError("the connection dropped")
                    return await real(statement, *args, **kwargs)

                session.execute = breaks
                await erase_repo.erase_everything(session, owner, STUCK)
            failed = False
        except RuntimeError:
            failed = True
        async with factory() as session:
            after = await snapshot(session)
        check(f"failing at '{where}' leaves every row as it was", failed and after == before, [t for t in before if before[t] != after[t]])


async def everything(factory, owner: str, stranger: str, ids: dict[str, str]) -> None:
    print("\n-- delete everything")
    async with factory() as session, session.begin():
        curated = await scalar(session, "select id from concepts where roadmap_id = cast(:r as uuid) and slug = 'a'", r=ids["curated"])
        await session.execute(text("insert into progress (user_id, roadmap_id, concept_id, status) values (cast(:u as uuid), cast(:r as uuid), cast(:c as uuid), 'done')"),
                              {"u": stranger, "r": ids["curated"], "c": str(curated)})
    async with factory() as session:
        kept = {name: {t: rows for t, rows in (await snapshot(session, only=ids[name])).items() if t != "progress"} for name in ("curated", "sample", "other")}
        others_ticks = await scalar(session, "select count(*) from progress where user_id <> cast(:u as uuid)", u=owner)
    was = await usage(factory, owner)
    check("the owner deletes everything: the two roadmaps that still had content", await delete(factory, lambda s: erase_repo.erase_everything(s, owner, STUCK)) == 2)
    async with factory() as session:
        for name in ("curated", "sample", "other"):
            now = {t: rows for t, rows in (await snapshot(session, only=ids[name])).items() if t != "progress"}
            label = {"curated": "the public curated roadmap", "sample": "the public sample", "other": "another learner's roadmap"}[name]
            check(f"{label} is exactly as before", now == kept[name], [t for t in kept[name] if kept[name][t] != now[t]])
        visitor = await repo.roadmap_access(session, UUID(ids["curated"]), str(uuid4()))
        check("and somebody else may still open it", visitor is not None and visitor.is_sample, visitor)
        check("none of the owner's ticks or settings are left",
              await scalar(session, "select (select count(*) from progress where user_id = cast(:u as uuid)) + (select count(*) from profiles where user_id = cast(:u as uuid))", u=owner) == 0)
        check("other people's ticks are kept", await scalar(session, "select count(*) from progress where user_id <> cast(:u as uuid)", u=owner) == others_ticks)
        check("nothing of the deleted roadmaps is left", [await left_of(session, m) for m in ("charlie", "delta")] == [{}, {}],
              [await left_of(session, m) for m in ("charlie", "delta")])
        check("a failed roadmap that built nothing still takes no daily place",
              await scalar(session, "select status from roadmaps where id = cast(:r as uuid)", r=ids["empty"]) == "failed")
        check("one that had built modules still takes its place", await scalar(session, "select status from roadmaps where id = cast(:r as uuid)", r=ids["partial"]) == "draft")
    check("the limits count exactly the same afterwards", await usage(factory, owner) == was, (was, await usage(factory, owner)))

    async with factory() as session:
        owners = {name: await snapshot(session, only=ids[name]) for name in ("curated", "sample")}
    check("another learner's delete everything empties only their own", await delete(factory, lambda s: erase_repo.erase_everything(s, stranger, STUCK)) == 1)
    async with factory() as session:
        check("it does not touch the public roadmaps of the owner",
              {name: {t: r for t, r in (await snapshot(session, only=ids[name])).items() if t != "progress"} for name in owners}
              == {name: {t: r for t, r in rows.items() if t != "progress"} for name, rows in owners.items()})
        check("and nothing of theirs is left", await left_of(session, "golf") == {}, await left_of(session, "golf"))

    print("\n-- the database's own refusals")
    empty = """update roadmaps set title = '', topics = '{}', preferred_channels = '{}', intake = '{}', outline = '{}', plan = '{}', review = '{}',
               analysis = '{}', erased_at = now() where id = cast(:r as uuid)"""
    for name, sql, constraint in (("marking the curated roadmap deleted", empty, "roadmaps_public_never_erased"),
                                  ("marking the sample deleted", empty, "roadmaps_public_never_erased"),
                                  ("an empty title without the mark", "update roadmaps set title = '' where id = cast(:r as uuid)", "roadmaps_erased_is_empty")):
        road = ids["sample" if "sample" in name else "curated"]
        try:
            async with factory() as session, session.begin():
                await session.execute(text(sql), {"r": road})
            check(f"refused: {name}", False, "it was written")
        except Exception as exc:
            check(f"refused: {name}", constraint in str(exc), str(exc)[:200])


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sql = MIGRATION.read_text(encoding="utf-8")
    owner, stranger = str(uuid4()), str(uuid4())                       # the copies have no link to the accounts table
    public_columns = "select table_name || '.' || column_name from information_schema.columns where table_schema = 'public'"
    async with engine.connect() as conn:
        public_before = {r[0] for r in await conn.execute(text(public_columns))}
        untitled = (await conn.execute(text("select count(*) from public.roadmaps where title = ''"))).scalar()
    check("no live roadmap has an empty title, so migration 014 would accept them all", "roadmaps.erased_at" in public_before or untitled == 0, untitled)

    async with rollback_only(engine) as factory:
        async with factory() as session:
            original = await make_copies(session, sql)
            names = [*OLD_TABLES, *NEW_TABLES]
            where = [await scalar(session, "select n.nspname from pg_class c join pg_namespace n on n.oid = c.relnamespace where c.oid = to_regclass(:t)", t=t)
                     for t in names]
            if not all(str(schema).startswith("pg_temp") for schema in where):
                raise SystemExit(f"Refusing to run: a table name does not point at its temporary copy ({where}).")
            await session.commit()
        async with factory() as session, session.begin():
            ids = {"full": await seed(session, owner, "alpha"),
                   "late": await seed(session, owner, "bravo", status="planning"),
                   "partial": await seed(session, owner, "charlie", status="failed"),
                   "empty": await seed(session, owner, "delta", status="failed", modules=False),
                   "curated": await seed(session, owner, "echo", sample=True, curated=True),
                   "sample": await seed(session, owner, "foxtrot", sample=True),
                   "other": await seed(session, stranger, "golf")}
        await one_roadmap(factory, owner, stranger, ids)
        await late_writes(factory, owner, ids)
        await all_or_nothing(factory, owner)
        await everything(factory, owner, stranger, ids)
        async with factory() as session:
            print("\n-- the undo")
            container = str(uuid4())
            await session.execute(text("""insert into roadmaps (id, user_id, title, topics, status, origin)
                                          values (cast(:r as uuid), cast(:u as uuid), 'hotel', '{}', 'draft', 'project')"""), {"r": container, "u": owner})
            for statement in undo_statements(sql):
                await session.execute(text(statement))
            check("the undo keeps a project's row, as a roadmap with no modules",
                  await scalar(session, "select origin from roadmaps where id = cast(:r as uuid)", r=container) == "generated")
            after = await columns(session)
            check("the undo gives back exactly the tables and columns from before 014", after == original, sorted(after ^ original))

    async with engine.connect() as conn:
        public_after = {r[0] for r in await conn.execute(text(public_columns))}
    check("the live tables are exactly as before", public_after == public_before, sorted(public_after ^ public_before))
    print(f"migration 014 on the live database: {'applied' if 'roadmaps.erased_at' in public_after else 'NOT applied'}")
    await engine.dispose()
    print(f"\n{len(FAILURES)} checks failed" if FAILURES else "\nAll checks passed.")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
