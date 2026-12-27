"""
smoke_curated_db.py - the curated importer's real SQL on the real database server, on COPIES of the tables, and rolled back.

Why this file exists: the unit tests cannot show that ticks survive an update, that a removed concept is hidden and comes back, or that the lock
and the changed queries are valid SQL. This does, before migration 013 has been applied and without applying it:
- Inside one transaction that is always rolled back, it makes TEMPORARY copies of the roadmap tables. Postgres looks in temporary tables first,
  so the app's own SQL uses the copies. The live tables are only read from and never locked against the site.
- It runs migration 013's real SQL on the copies, and at the end its real undo.
- The copies get the same "delete cascades" as the real tables, so a tick would be lost if the importer ever deleted a concept.
Made-up content only. No quota is used. Run from backend/:  python -m scripts.smoke_curated_db   (exit 1 if a check fails)
"""
import asyncio
import re
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text

from app.api import access
from app.db import curated_repo, curated_view_repo, path_repo, progress_repo, repo
from app.db.session import engine
from scripts import import_roadmap as script
from scripts.rollback_only import rollback_only
from tests import fakes_curated as fakes

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "013_curated_import.sql"
COPIED = ("roadmaps", "modules", "concepts", "concept_edges", "path_steps", "progress", "learner_profiles", "jobs")
CASCADES = (("modules", "roadmap_id", "roadmaps"), ("concepts", "roadmap_id", "roadmaps"), ("concepts", "module_id", "modules"),
            ("concept_edges", "source_id", "concepts"), ("concept_edges", "target_id", "concepts"), ("path_steps", "concept_id", "concepts"),
            ("progress", "concept_id", "concepts"), ("progress", "roadmap_id", "roadmaps"))
SHARED = ("resources", "transcript_chunks", "segment_judgements", "market_snapshots")       # what other roadmaps search
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"  -> {detail}"))
    if not ok:
        FAILURES.append(name)


def statements(sql: str) -> list[str]:
    """The migration's statements for the temporary copies: no comments, no begin/commit, `public.` pointed at the temporary schema."""
    code = "\n".join(re.sub(r"--.*", "", line) for line in sql.splitlines()).replace("public.", "pg_temp.")
    return [s.strip() for s in code.split(";") if s.strip() and s.strip() not in ("begin", "commit")]


def undo_statements(sql: str) -> list[str]:
    """The undo written in the migration's header comment."""
    block = sql[sql.index("--   begin;"):sql.index("--   commit;")]
    return statements("\n".join(line.removeprefix("--") for line in block.splitlines()))


async def columns(session, schema: str) -> set[str]:
    rows = await session.execute(text("""select c.relname || '.' || a.attname from pg_attribute a join pg_class c on c.oid = a.attrelid
                                         join pg_namespace n on n.oid = c.relnamespace
                                         where n.nspname like :s and c.relkind in ('r', 'p') and a.attnum > 0 and not a.attisdropped
                                               and c.relname = any(:t)"""), {"s": schema, "t": [*COPIED, "roadmap_versions"]})
    return {r[0] for r in rows}


async def shared_counts(session) -> list[int]:
    return [int((await session.execute(text(f"select count(*) from public.{t}"))).scalar()) for t in SHARED]


async def make_copies(session, sql: str) -> set[str]:
    """Temporary copies with migration 013 on them. Returns the columns they had BEFORE it."""
    for table in COPIED:
        await session.execute(text(f"create temporary table {table} (like public.{table} including all) on commit drop"))
    for table, column, parent in CASCADES:
        await session.execute(text(f"alter table pg_temp.{table} add foreign key ({column}) references pg_temp.{parent}(id) on delete cascade"))
    before = await columns(session, "pg_temp%")
    if "roadmaps.origin" in before:                                   # 013 has been applied since: the copies already have it
        await session.execute(text("create temporary table roadmap_versions (like public.roadmap_versions including all) on commit drop"))
    else:
        for statement in statements(sql):
            await session.execute(text(statement))
    return before


async def scalar(session, sql: str, **params):
    return (await session.execute(text(sql), params)).scalar()


async def concept_row(session, rid: str, slug: str):
    return (await session.execute(text("""select id, title, removed_at is not null as hidden from concepts
                                          where roadmap_id = cast(:r as uuid) and slug = :s"""), {"r": rid, "s": slug})).mappings().one()


async def import_file(factory, rid: str | None, user: str, file: dict) -> tuple[str, int]:
    """As the script does it: a preview, then the write in one transaction."""
    async with factory() as session:
        state, _ = await curated_repo.preview(session, rid, curated_repo.desired_of(file))
    async with factory() as session, session.begin():
        return await curated_repo.apply_import(session, rid, user, file, seen_version=state.version)


async def versions(factory, rid: str) -> list[int]:
    async with factory() as session:
        return [r[0] for r in await session.execute(text("select version from roadmap_versions where roadmap_id = cast(:r as uuid) order by 1"), {"r": rid})]


def edited() -> dict:
    """The second version of the made-up file: c1 gets a new title, c2 moves to the other module, c3 is removed, c9 is new."""
    data = fakes.roadmap()
    data["concepts"][0]["title"] = "A changed title"
    data["concepts"][1].update(module="one-m2", prerequisites=["c1"])
    del data["concepts"][2]
    data["concepts"][2]["prerequisites"] = []
    data["concepts"].append(fakes.concept(9, "one-m2"))
    return data


async def the_import(factory, user: str) -> str:
    print("\n-- first import")
    first = fakes.file_of(fakes.roadmap())
    async with factory() as session:
        _, changes = await curated_repo.preview(session, None, curated_repo.desired_of(first))
    check("the preview of a new roadmap adds all 4 concepts and hides nothing", (len(changes.added), changes.hidden) == (4, []), changes)
    rid, version = await import_file(factory, None, user, first)
    async with factory() as session:
        counts = [await scalar(session, f"select count(*) from {t} where roadmap_id = cast(:r as uuid)", r=rid)
                  for t in ("modules", "concepts", "concept_edges", "path_steps")]
        built = await scalar(session, "select count(*) from path_steps where roadmap_id = cast(:r as uuid) and built_at is not null", r=rid)
        head = (await session.execute(text("select origin, status, user_id, plan->>'label' as label from roadmaps where id = cast(:r as uuid)"),
                                      {"r": rid})).mappings().one()
    check("2 modules, 4 concepts, 2 edges, 4 prepared steps, version 1", (counts, built, version) == ([2, 4, 2, 4], 4, 1), (counts, built, version))
    check("it is curated, ready and private to the owner", (head["origin"], head["status"], str(head["user_id"]), head["label"])
          == ("curated", "ready", user, "Curated roadmap"), dict(head))

    print("\n-- ticks, then a changed file")
    async with factory() as session:
        ids = {slug: (await concept_row(session, rid, slug))["id"] for slug in ("c1", "c2", "c3")}
    async with factory() as session, session.begin():
        for slug in ids:
            saved = await progress_repo.set_done(session, UUID(rid), ids[slug], user, True)
    check("3 concepts ticked of 4", (saved.progress.done, saved.progress.total) == (3, 4), saved)
    second = fakes.file_of(edited())
    async with factory() as session:
        _, changes = await curated_repo.preview(session, rid, curated_repo.desired_of(second))
    check("the preview says: add c9, hide c3, change c1's title, move c2",
          (changes.added, changes.hidden, changes.changed.get("c1"), "module" in changes.changed.get("c2", [])) == (["c9"], ["c3"], ["title"], True), changes)
    check("previewing wrote nothing", await versions(factory, rid) == [1])
    await import_file(factory, rid, user, second)
    async with factory() as session:
        c1, c3 = await concept_row(session, rid, "c1"), await concept_row(session, rid, "c3")
        summary = await progress_repo.load_summary(session, UUID(rid), user)
        ticks = await scalar(session, "select count(*) from progress where roadmap_id = cast(:r as uuid) and status = 'done'", r=rid)
        steps = await scalar(session, "select count(*) from path_steps where concept_id = cast(:c as uuid)", c=str(ids["c3"]))
    check("the changed title kept the same row", (c1["id"], c1["title"]) == (ids["c1"], "A changed title"), dict(c1))
    check("so the tick on it survived", ids["c1"] in summary.done_concept_ids, summary)
    check("the moved concept kept its tick", ids["c2"] in summary.done_concept_ids, summary)
    check("the removed concept is hidden, not deleted, with no path step", (c3["id"], c3["hidden"], steps) == (ids["c3"], True, 0), (dict(c3), steps))
    check("all 3 tick rows are still stored; 2 of 4 shown concepts count as done", (ticks, summary.done, summary.total) == (3, 2, 4), (ticks, summary))
    async with factory() as session:
        refused = await progress_repo.set_done(session, UUID(rid), ids["c3"], user, False)
    check("a hidden concept cannot be ticked or unticked", refused is None, refused)

    print("\n-- going back")
    async with factory() as session, session.begin():
        now = await curated_repo.go_back(session, rid, seen_version=2)
    async with factory() as session:
        c1, c3, c9 = [await concept_row(session, rid, s) for s in ("c1", "c3", "c9")]
        summary = await progress_repo.load_summary(session, UUID(rid), user)
    check("version 1 is shown again: old title, c3 back, c9 hidden", (now, c1["title"], c3["hidden"], c9["hidden"]) == (1, "Concept 1", False, True),
          (now, dict(c1), dict(c3), dict(c9)))
    check("with all 3 ticks", (summary.done, summary.total) == (3, 4), summary)
    check("both files are still saved", await versions(factory, rid) == [1, 2])
    for seen, words in ((1, "no earlier version"), (2, "changed after the preview")):
        try:
            async with factory() as session, session.begin():
                await curated_repo.go_back(session, rid, seen_version=seen)
            check(f"going back refused: {words}", False, "it went back")
        except curated_repo.ImportRefused as exc:
            check(f"going back refused: {words}", words in str(exc), exc)

    print("\n-- all or nothing")
    async with factory() as session:
        try:
            async with session.begin():
                real = session.execute

                async def breaks(statement, *args, **kwargs):
                    if "insert into path_steps" in str(statement):
                        raise RuntimeError("the connection dropped")
                    return await real(statement, *args, **kwargs)

                session.execute = breaks
                await curated_repo.apply_import(session, rid, user, second, seen_version=1)
        except RuntimeError:
            pass
    async with factory() as session:
        title = (await concept_row(session, rid, "c1"))["title"]
        steps = await scalar(session, "select count(*) from path_steps where roadmap_id = cast(:r as uuid)", r=rid)
    check("a failure near the end leaves the roadmap as it was", (title, steps, await versions(factory, rid)) == ("Concept 1", 4, [1, 2]), (title, steps))
    return rid


async def the_lock(factory, user: str, rid: str) -> None:
    print("\n-- the lock and the changed queries")
    async with factory() as session:
        mine = await repo.roadmap_access(session, UUID(rid), user)
        check("roadmap_access marks it curated", mine is not None and mine.is_curated and mine.is_owner, mine)
        try:
            await access.require_writable(session, UUID(rid), user)
            check("agents and edits are refused (403)", False, "allowed")
        except Exception as exc:                                                    # HTTPException
            check("agents and edits are refused (403)", getattr(exc, "status_code", None) == 403, exc)
        check("planning it again is refused", await repo.has_saved_work(session, UUID(rid)))
        check("the current screens do not serve it",
              (await repo.load_roadmap(session, UUID(rid), user), await path_repo.load_path(session, UUID(rid), user)) == (None, None))
        listed = await progress_repo.list_roadmaps(session, user)
        check("My roadmaps lists it as curated, counting only what is shown",
              [(r.curated, r.modules, r.prepared_modules, r.concepts, r.done) for r in listed] == [(True, 2, 2, 4, 3)], listed)
        overview = await curated_view_repo.load_overview(session, UUID(rid), user)
        check("its own screens read the overview: 1 stage, 2 modules, 4 concepts, 3 ticked",
              ([s.id for s in overview.stages], [len(m.concept_ids) for m in overview.stages[0].modules], overview.progress.done)
              == (["one"], [2, 2], 3), overview)
        stage = await curated_view_repo.load_stage(session, UUID(rid), "one", user)
        first_step = stage.steps[0]
        check("and one stage: 4 concepts, 4 steps in order, the file's video and its tick",
              (len(stage.roadmap.concepts), [s.position for s in stage.steps], first_step.segments[0].ref, first_step.done)
              == (4, [1, 2, 3, 4], "vid00000001:60-600", True), first_step)
        stranger = str(uuid4())
        check("a stranger and an anonymous visitor see neither",
              [await curated_view_repo.load_overview(session, UUID(rid), who) for who in (stranger, None)] == [None, None]
              and await curated_view_repo.load_stage(session, UUID(rid), "one", stranger) is None)
        check("an unknown stage is not found", await curated_view_repo.load_stage(session, UUID(rid), "nope", user) is None)
        check("the overview computes the hours: four 9-minute stretches, nothing marked Interview first",
              (overview.time.video_minutes, overview.time.practice_minutes, overview.interview_time.video_minutes,
               overview.stages[0].outcome, [m.interview_ids for m in overview.stages[0].modules]) == (36, 0, 0, "Explain it.", [[], []]), overview)
    async with factory() as session, session.begin():                              # a generated roadmap must behave as before
        other = str(uuid4())
        await session.execute(text("""insert into roadmaps (id, user_id, title, topics, status) values
                                      (cast(:r as uuid), cast(:u as uuid), 'Generated', cast(:t as text[]), 'ready')"""), {"r": other, "u": user, "t": ["x"]})
        module = await scalar(session, "insert into modules (roadmap_id, title, position) values (cast(:r as uuid), 'M', 1) returning id", r=other)
        concept = await scalar(session, """insert into concepts (roadmap_id, module_id, slug, title, level) values
                                           (cast(:r as uuid), cast(:m as uuid), 'x', 'X', 'core') returning id""", r=other, m=str(module))
        await session.execute(text("insert into path_steps (roadmap_id, position, concept_id) values (cast(:r as uuid), 1, cast(:c as uuid))"),
                              {"r": other, "c": str(concept)})
    async with factory() as session:
        view = await repo.load_roadmap(session, UUID(other), user)
        path = await path_repo.load_path(session, UUID(other), user)
        listed = await progress_repo.list_roadmaps(session, user)
        theirs = await repo.roadmap_access(session, UUID(other), user)
    check("a generated roadmap still loads, lists and can be changed", view is not None and len(view.concepts) == 1 and len(path.steps) == 1
          and [r.id for r in listed if not r.curated] == [UUID(other)] and not theirs.is_curated, (view, listed, theirs))
    try:
        async with factory() as session, session.begin():
            await curated_repo.write_roadmap(session, other, curated_repo.desired_of(fakes.file_of(fakes.roadmap())), 1)
        check("the importer refuses to write a generated roadmap", False, "written")
    except curated_repo.ImportRefused:
        check("the importer refuses to write a generated roadmap", True)


async def across_stages(factory, user: str) -> None:
    print("\n-- two stages: links that cross, and a public sample")
    data = fakes.roadmap(1, 2, stage="one", title="Two stages")
    second = fakes.roadmap(1, 2, stage="two", first=3)
    second["concepts"][0]["prerequisites"] = ["c2"]
    data["concepts"][1].update(interview_first=True, priority="must",
                               practice=[{"type": "exercise", "title": "Try it", "instructions": "Do it.\nThen check.", "minutes": 15, "hint": "Start small."}])
    data["stages"][0]["project"] = {"type": "project", "title": "Build", "instructions": "Build it.", "minutes": 60}
    data.update(sources=[{"title": "A syllabus", "url": "https://example.org/s"}], sources_note="Read in June.", author_hours=5)
    for key in ("stages", "modules", "concepts"):
        data[key] += second[key]
    rid, _ = await import_file(factory, None, user, fakes.file_of(data))
    async with factory() as session:
        overview = await curated_view_repo.load_overview(session, UUID(rid), user)
        one = await curated_view_repo.load_stage(session, UUID(rid), "one", user)
        two = await curated_view_repo.load_stage(session, UUID(rid), "two", user)
    modules = [s.modules[0].id for s in overview.stages]
    check("the overview links module one to module two", [(x.source, x.target) for x in overview.links] == [tuple(modules)], overview.links)
    check("stage two holds only its own concepts and edges",
          ([c.slug for c in two.roadmap.concepts], [(e.source, e.target) for e in two.roadmap.edges]) == (["c3", "c4"], [("c3", "c4")]), two.roadmap)
    check("and says what it needs from stage one, and the other way round",
          [(o.concept_slug, o.direction, o.slug, o.stage_id) for o in two.outside + one.outside]
          == [("c3", "needs", "c2", "one"), ("c2", "unlocks", "c3", "two")], (one.outside, two.outside))
    check("sources, the author's estimate and the stage project are read back",
          ([s.title for s in overview.sources], overview.sources_note, overview.author_hours, overview.stages[0].project.title,
           overview.time.practice_minutes, overview.interview_time.practice_minutes) == (["A syllabus"], "Read in June.", 5, "Build", 75, 15), overview)
    check("priority, the Interview first mark and practice come with the stage",
          (one.extras["c2"].priority, one.extras["c2"].interview_first, one.extras["c2"].practice[0].instructions, one.extras["c1"].interview_first)
          == ("must", True, "Do it.\nThen check.", False), one.extras)
    check("a prerequisite from another stage says whether it is in that list", [o.interview_first for o in two.outside] == [True], two.outside)
    async with factory() as session, session.begin():
        await session.execute(text("update roadmaps set is_sample = true where id = cast(:r as uuid)"), {"r": rid})
    async with factory() as session:
        public = await curated_view_repo.load_stage(session, UUID(rid), "two", None)
        check("flagged as a sample, anybody may read it, with nothing ticked", public is not None and public.roadmap.progress.done == 0, public)
    async with factory() as session, session.begin():
        await session.execute(text("delete from roadmaps where id = cast(:r as uuid)"), {"r": rid})       # later checks count the others


async def a_stage_added_later(factory, user: str) -> None:
    print("\n-- a stage added later, between two others")
    def stages(*numbers: int) -> dict:
        data = fakes.roadmap(1, 2, stage="s7", first=70, title="Added later")
        data["stages"], data["modules"], data["concepts"] = [], [], []
        for number in numbers:
            part = fakes.roadmap(1, 2, stage=f"s{number}", first=number * 10)
            for key in ("stages", "modules", "concepts"):
                data[key] += part[key]
        return data

    rid, _ = await import_file(factory, None, user, fakes.file_of(stages(7, 9)))
    async with factory() as session:
        ids = {slug: (await concept_row(session, rid, slug))["id"] for slug in ("c71", "c90")}
    async with factory() as session, session.begin():
        for concept_id in ids.values():
            await progress_repo.set_done(session, UUID(rid), concept_id, user, True)
    await import_file(factory, rid, user, fakes.file_of(stages(7, 8, 9)))
    async with factory() as session:
        overview = await curated_view_repo.load_overview(session, UUID(rid), user)
        summary = await progress_repo.load_summary(session, UUID(rid), user)
    check("stage 8 shows between 7 and 9", [s.id for s in overview.stages] == ["s7", "s8", "s9"], [s.id for s in overview.stages])
    check("both ticks are still there, on the same rows: 2 of 6 done",
          (set(summary.done_concept_ids), summary.done, summary.total) == (set(ids.values()), 2, 6), summary)
    async with factory() as session, session.begin():
        await session.execute(text("delete from roadmaps where id = cast(:r as uuid)"), {"r": rid})       # later checks count the others


async def publishing(factory, owner: str) -> None:
    """Publish and unpublish through the command, with the owner, a visitor who ticks, a second signed-in learner and a signed-out stranger."""
    print("\n-- public and private again, with other people")
    visitor, second = str(uuid4()), str(uuid4())
    rid, _ = await import_file(factory, None, owner, fakes.file_of(fakes.roadmap(title="Public roadmap")))
    road = UUID(rid)
    async with factory() as session:
        ids = {slug: (await concept_row(session, rid, slug))["id"] for slug in ("c1", "c2", "c3")}

    async def tick(who: str, slug: str, done: bool = True):
        async with factory() as session, session.begin():
            return await progress_repo.set_done(session, road, ids[slug], who, done)

    async def seen(who: str | None):
        async with factory() as session:
            return (await curated_view_repo.load_overview(session, road, who), await curated_view_repo.load_stage(session, road, "one", who))

    async def mine(who: str):
        async with factory() as session:
            return {r.id: r for r in await progress_repo.list_roadmaps(session, who)}

    answers: list[str] = []
    reply = {"yes": False}
    real = script._agreed
    script._agreed = lambda question: answers.append(question) or reply["yes"]
    try:
        check("before publishing a visitor and a stranger see nothing and cannot tick",
              (await seen(visitor), await seen(None), await tick(visitor, "c1")) == ((None, None), (None, None), None))
        await tick(owner, "c1")
        await script.publish_step(factory, rid, True)
        check("publish asks, and 'no' changes nothing", len(answers) == 1 and await seen(None) == (None, None), answers)
        reply["yes"] = True
        await script.publish_step(factory, rid, True)
        overview, stage = await seen(None)
        check("after 'yes' a signed-out stranger reads it, with nothing ticked",
              overview is not None and overview.is_sample and stage is not None and overview.progress.done == stage.roadmap.progress.done == 0)

        await tick(visitor, "c2")
        await tick(visitor, "c3")
        done = {}
        for name, who in (("owner", owner), ("visitor", visitor), ("second", second)):
            overview, stage = await seen(who)
            done[name] = (set(overview.progress.done_concept_ids), {s.concept_id for s in stage.steps if s.done})
        check("each learner sees only their own ticks",
              done == {"owner": ({ids["c1"]},) * 2, "visitor": ({ids["c2"], ids["c3"]},) * 2, "second": (set(), set())}, done)

        async with factory() as session, session.begin():                          # the owner's job must not show in anybody else's list
            await session.execute(text("""insert into jobs (id, user_id, roadmap_id, kind, status, stage)
                                          values (gen_random_uuid(), cast(:u as uuid), cast(:r as uuid), 'generate', 'failed', 'x')"""),
                                  {"u": owner, "r": rid})
        owners, visitors, seconds = (await mine(owner)).get(road), (await mine(visitor)).get(road), (await mine(second)).get(road)
        check("it stays in the owner's My roadmaps, with the owner's 1 tick", owners is not None and owners.done == 1 and owners.curated, owners)
        check("it is in the ticking visitor's My roadmaps, with their 2 ticks and none of the owner's job",
              visitors is not None and (visitors.done, visitors.latest_job) == (2, None) and owners.latest_job is not None, visitors)
        check("it is not in the second learner's, who ticked nothing", seconds is None, seconds)

        answered = [x for who in (None, visitor, second) for x in await seen(who)]
        answered += list((await mine(visitor)).values())
        sent = " ".join(x.model_dump_json() for x in answered)
        private = [owner, "user_id", "email", "owner"]
        check("nothing sent to others holds the owner's account id or a field naming an account", not [p for p in private if p in sent],
              [p for p in private if p in sent])

        reply["yes"] = False
        await script.publish_step(factory, rid, False)
        check("unpublish asks, and 'no' changes nothing", (await seen(None))[0] is not None and len(answers) == 3, answers)
        reply["yes"] = True
        await script.publish_step(factory, rid, False)
        async with factory() as session:
            stored = await scalar(session, "select count(*) from progress where roadmap_id = cast(:r as uuid) and status = 'done'", r=rid)
        check("unpublished: strangers and learners see nothing and cannot tick",
              (await seen(None), await seen(visitor), await tick(visitor, "c1")) == ((None, None), (None, None), None))
        check("it left the visitor's list but not the owner's, and all 3 ticks are stored",
              (await mine(visitor)).get(road) is None and (await mine(owner))[road].done == 1 and stored == 3, stored)
        await script.publish_step(factory, rid, True)
        check("published again, the visitor's ticks are back", (await seen(visitor))[0].progress.done == 2)
        before = len(answers)
        await script.publish_step(factory, rid, True)
        check("publishing a public roadmap asks nothing", len(answers) == before, answers)
        await tick(visitor, "c2", False)
        await tick(visitor, "c3", False)
        check("a visitor who unticked everything no longer lists it", (await mine(visitor)).get(road) is None)

        async with factory() as session, session.begin():                          # the generated sample follows the same rule
            sample, module = str(uuid4()), str(uuid4())
            await session.execute(text("""insert into roadmaps (id, user_id, title, topics, status, is_sample) values
                                          (cast(:r as uuid), cast(:u as uuid), 'Generated sample', cast(:t as text[]), 'ready', true)"""),
                                  {"r": sample, "u": owner, "t": ["x"]})
            await session.execute(text("insert into modules (id, roadmap_id, title, position) values (cast(:m as uuid), cast(:r as uuid), 'M', 1)"),
                                  {"m": module, "r": sample})
            concept = await scalar(session, """insert into concepts (roadmap_id, module_id, slug, title, level) values
                                               (cast(:r as uuid), cast(:m as uuid), 'x', 'X', 'core') returning id""", r=sample, m=module)
        hidden = (await mine(visitor)).get(UUID(sample)) is None and (await mine(owner)).get(UUID(sample)) is None
        async with factory() as session, session.begin():
            await progress_repo.set_done(session, UUID(sample), concept, visitor, True)
        listed = (await mine(visitor)).get(UUID(sample))
        check("a generated sample is listed only for someone who ticked it",
              hidden and listed is not None and (listed.done, listed.curated) == (1, False) and (await mine(owner)).get(UUID(sample)) is None, listed)
    finally:
        script._agreed = real
        async with factory() as session, session.begin():                          # later checks count the others
            await session.execute(text("delete from roadmaps where title in ('Public roadmap', 'Generated sample')"))


async def the_command(factory, user: str, folder: Path) -> None:
    print("\n-- the command's own steps")
    plan = curated_repo.desired_of(fakes.file_of(fakes.roadmap(title="Second roadmap")))
    answers: list[str] = []
    real = (script._agreed, curated_repo.user_id_for_email)

    async def one_account(_, email):
        return user if email == "owner@example.com" else None

    def agreed(question):
        answers.append(question)
        return len(answers) > 1 and "HIDES" not in question          # "no" to the first question, "no" to hiding

    script._agreed, curated_repo.user_id_for_email = agreed, one_account
    try:
        args = dict(roadmap_id=None, new=True, preview_path=folder / "made-up.preview.txt")
        file = fakes.file_of(fakes.roadmap(title="Second roadmap"))

        async def count():
            async with factory() as session:
                return await scalar(session, "select count(*) from roadmaps where origin = 'curated'")

        for owner, words in ((None, "--owner"), ("nobody@example.com", "No account")):
            try:
                await script.import_step(factory, plan, file, write=True, owner=owner, **args)
                check(f"a new roadmap without a known owner is refused ({words})", False)
            except script.Refused as exc:
                check(f"a new roadmap without a known owner is refused ({words})", words in str(exc), exc)
        await script.import_step(factory, plan, file, write=False, owner=None, **args)
        await script.import_step(factory, plan, file, write=True, owner="owner@example.com", **args)
        check("without --import, or answering no, nothing is written", await count() == 1, await count())
        await script.import_step(factory, plan, file, write=True, owner="owner@example.com", **args)
        check("answering yes writes it", await count() == 2 and len(answers) == 2, (await count(), answers))

        async with factory() as session:
            second = next(i for i, name in await curated_repo.curated_roadmaps(session) if name == "Second roadmap")
        smaller = fakes.file_of(fakes.roadmap(1, 2, title="Second roadmap"))
        await script.import_step(factory, curated_repo.desired_of(smaller), smaller, write=True, owner=None, roadmap_id=None, new=False,
                                 preview_path=args["preview_path"])
        check("hiding is asked about separately, and 'no' writes nothing",
              "HIDES the 2 concepts" in answers[-1] and await versions(factory, second) == [1], (answers[-2:], await versions(factory, second)))
    finally:
        script._agreed, curated_repo.user_id_for_email = real


async def many_versions_and_a_big_one(factory, user: str, rid: str) -> None:
    print("\n-- the last 10 files, and the size limit")
    for n in range(12):
        data = fakes.roadmap()
        data["concepts"][0]["title"] = f"Title number {n}"
        await import_file(factory, rid, user, fakes.file_of(data))
    kept = await versions(factory, rid)
    check("only the last 10 files are kept (a file after going back replaces the newer one)", kept == list(range(4, 14)), kept)

    big = fakes.roadmap(200, 4)
    started = time.perf_counter()
    big_id, _ = await import_file(factory, None, user, fakes.file_of(big))
    first = time.perf_counter() - started
    async with factory() as session:
        stored = [await scalar(session, f"select count(*) from {t} where roadmap_id = cast(:r as uuid)", r=big_id)
                  for t in ("modules", "concepts", "path_steps")]
    check("200 modules and 800 concepts import", stored == [200, 800, 800], stored)
    async with factory() as session:                                  # temporary tables have no statistics until asked; live ones do
        for table in (*COPIED, "roadmap_versions"):
            await session.execute(text(f"analyze {table}"))
        await session.commit()
    big["concepts"][0]["title"] = "Changed"
    started = time.perf_counter()
    await import_file(factory, big_id, user, fakes.file_of(big))
    print(f"     first import {first:.1f} s, updating it {time.perf_counter() - started:.1f} s (from this computer)")


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sql = MIGRATION.read_text(encoding="utf-8")
    user = str(uuid4())                                               # the copies have no link to the accounts table
    folder = Path(__file__).resolve().parent / "output"
    folder.mkdir(exist_ok=True)
    async with engine.connect() as conn:
        public_before = {r[0] for r in await conn.execute(text(
            "select table_name || '.' || column_name from information_schema.columns where table_schema = 'public'"))}

    async with rollback_only(engine) as factory:
        async with factory() as session:
            original = await make_copies(session, sql)
            where = [await scalar(session, "select n.nspname from pg_class c join pg_namespace n on n.oid = c.relnamespace where c.oid = to_regclass(:t)", t=t)
                     for t in (*COPIED, "roadmap_versions")]
            if not all(str(schema).startswith("pg_temp") for schema in where):
                raise SystemExit(f"Refusing to run: a table name does not point at its temporary copy ({where}).")
            await session.commit()
        async with factory() as session:
            shared = await shared_counts(session)
        rid = await the_import(factory, user)
        await the_lock(factory, user, rid)
        await across_stages(factory, user)
        await a_stage_added_later(factory, user)
        await publishing(factory, user)
        await the_command(factory, user, folder)
        await many_versions_and_a_big_one(factory, user, rid)
        async with factory() as session:
            check("nothing was added to the tables other roadmaps search", await shared_counts(session) == shared, await shared_counts(session))
            if "roadmaps.origin" not in original:
                print("\n-- the undo")
                for statement in undo_statements(sql):
                    await session.execute(text(statement))
                after = await columns(session, "pg_temp%")
                check("the undo gives back exactly the columns from before 013", after == original, sorted(after ^ original))

    async with engine.connect() as conn:
        public_after = {r[0] for r in await conn.execute(text(
            "select table_name || '.' || column_name from information_schema.columns where table_schema = 'public'"))}
    check("the live tables are exactly as before", public_after == public_before, sorted(public_after ^ public_before))
    print(f"migration 013 on the live database: {'applied' if 'roadmaps.origin' in public_after else 'NOT applied'}")
    await engine.dispose()
    print(f"\n{len(FAILURES)} checks failed" if FAILURES else "\nAll checks passed.")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
