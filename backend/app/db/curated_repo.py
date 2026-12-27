"""
curated_repo.py - the database side of importing a curated roadmap: find it, write it, keep its earlier files, go back (needs migration 013).

Why this file exists:
- Importing again must keep everyone's ticks. Ticks point at a concept's row, so a concept is updated in place (found by its id in the file) and is
  NEVER deleted; one that is no longer in the file is hidden with `removed_at`, and comes back, ticks and all, when a file names it again.
- Edges and path steps hold nothing a learner made, so they are simply replaced.
- Every imported file is saved in `roadmap_versions` (the last 10). `roadmaps.plan.version` says which one is shown; going back shows the one before.
- Nothing is written to the tables other roadmaps search (resources, transcripts, judge scores, market analyses).

No function here commits: the caller puts the whole import in ONE transaction, so it happens completely or not at all.
Only a roadmap whose `origin` is 'curated' can be written.
"""
import json
from dataclasses import dataclass, field
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms.curated_plan import Changes, Desired, build_desired, compare

KEPT_VERSIONS = 10


class ImportRefused(Exception):
    """Nothing may be written; the message says why."""


@dataclass
class State:
    """A curated roadmap as it is stored now."""
    roadmap_id: str | None = None                     # None = not imported yet
    title: str = ""
    version: int = 0                                  # the file that is shown
    file: dict | None = None                          # that file: {"roadmap": ..., "videos": ..., "files": [...]}
    visible: set[str] = field(default_factory=set)    # concept slugs shown
    removed: set[str] = field(default_factory=set)    # concept slugs hidden
    modules: set[str] = field(default_factory=set)    # module slugs with a shown concept


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def is_ready(session: AsyncSession) -> bool:
    """False until migration 013 has run."""
    return bool((await session.execute(text("select to_regclass('roadmap_versions') is not null"))).scalar())


async def curated_roadmaps(session: AsyncSession) -> list[tuple[str, str]]:
    rows = await session.execute(text("select id, title from roadmaps where origin = 'curated' order by created_at"))
    return [(str(r[0]), r[1]) for r in rows]


async def user_id_for_email(session: AsyncSession, email: str) -> str | None:
    row = (await session.execute(text("select id from auth.users where lower(email) = lower(:e)"), {"e": email})).first()
    return None if row is None else str(row[0])


async def load_state(session: AsyncSession, roadmap_id: str, *, lock: bool = False, with_file: bool = True) -> State:
    """`lock` holds the roadmap's row until the transaction ends, so two imports cannot mix. The saved file can be a megabyte or more, so a
    caller that does not compare against it says `with_file=False`."""
    head = (await session.execute(
        text(f"""select title, coalesce((plan->>'version')::int, 0) as version from roadmaps
                 where id = cast(:r as uuid) and origin = 'curated'{' for update' if lock else ''}"""), {"r": roadmap_id})).first()
    if head is None:
        raise ImportRefused(f"There is no curated roadmap with the id {roadmap_id}.")
    state = State(roadmap_id=roadmap_id, title=head[0], version=head[1])
    if with_file:
        state.file = await load_file(session, roadmap_id, state.version)
    rows = await session.execute(
        text("""select c.slug, c.removed_at is null, m.slug from concepts c join modules m on m.id = c.module_id
                where c.roadmap_id = cast(:r as uuid)"""), {"r": roadmap_id})
    for slug, shown, module in rows:
        (state.visible if shown else state.removed).add(slug)
        if shown:
            state.modules.add(module)
    return state


async def load_file(session: AsyncSession, roadmap_id: str, version: int) -> dict | None:
    row = (await session.execute(text("select file from roadmap_versions where roadmap_id = cast(:r as uuid) and version = :v"),
                                 {"r": roadmap_id, "v": version})).first()
    return None if row is None else _json(row[0])


async def version_before(session: AsyncSession, roadmap_id: str, version: int) -> int | None:
    return (await session.execute(text("select max(version) from roadmap_versions where roadmap_id = cast(:r as uuid) and version < :v"),
                                  {"r": roadmap_id, "v": version})).scalar()


async def create_roadmap(session: AsyncSession, user_id: str, desired: Desired) -> str:
    """The empty roadmap row, private to `user_id`."""
    roadmap_id = str(uuid4())
    await session.execute(
        text("""insert into roadmaps (id, user_id, title, topics, status, origin)
                values (cast(:r as uuid), cast(:u as uuid), :t, cast(:topics as text[]), 'ready', 'curated')"""),
        {"r": roadmap_id, "u": user_id, "t": desired.title, "topics": desired.topics})
    return roadmap_id


async def save_file(session: AsyncSession, roadmap_id: str, after: int, file: dict) -> int:
    """Keep a newly imported file as the version after the one shown. Files newer than the shown one (left by going back) are replaced."""
    args = {"r": roadmap_id, "v": after}
    await session.execute(text("delete from roadmap_versions where roadmap_id = cast(:r as uuid) and version > :v"), args)
    await session.execute(text("insert into roadmap_versions (roadmap_id, version, file) values (cast(:r as uuid), :v, cast(:f as jsonb))"),
                          {"r": roadmap_id, "v": after + 1, "f": json.dumps(file, ensure_ascii=False)})
    await session.execute(text("delete from roadmap_versions where roadmap_id = cast(:r as uuid) and version <= :v"),
                          {"r": roadmap_id, "v": after + 1 - KEPT_VERSIONS})
    return after + 1


async def write_roadmap(session: AsyncSession, roadmap_id: str, desired: Desired, version: int) -> None:
    """Make the stored roadmap show `desired`. The roadmap must be curated (checked here again) and the caller holds the transaction."""
    r = {"r": roadmap_id}
    updated = await session.execute(
        text("""update roadmaps set title = :t, topics = cast(:topics as text[]), status = 'ready', plan = cast(:plan as jsonb)
                where id = cast(:r as uuid) and origin = 'curated'"""),
        {**r, "t": desired.title, "topics": desired.topics, "plan": json.dumps({**desired.plan, "version": version}, ensure_ascii=False)})
    if updated.rowcount != 1:
        raise ImportRefused("Only a curated roadmap can be written.")

    # Positions are unique per roadmap, so every module first steps aside to a negative one. Modules not in the file go after the others.
    await session.execute(text("update modules set position = -position where roadmap_id = cast(:r as uuid)"), r)
    await session.execute(
        text("""insert into modules (roadmap_id, slug, title, stage_slug, position, resolved)
                values (cast(:r as uuid), :slug, :title, :stage, :position, true)
                on conflict (roadmap_id, slug) where slug is not null
                do update set title = excluded.title, stage_slug = excluded.stage_slug, position = excluded.position"""),
        [{**r, **m} for m in desired.modules])
    await session.execute(
        text("""update modules m set position = :n + old.i
                from (select id, row_number() over (order by position desc) as i from modules
                      where roadmap_id = cast(:r as uuid) and position < 0) old
                where m.id = old.id"""), {**r, "n": len(desired.modules)})
    module_ids = {slug: str(i) for slug, i in await session.execute(text("select slug, id from modules where roadmap_id = cast(:r as uuid)"), r)}

    await session.execute(
        text("""insert into concepts (roadmap_id, module_id, slug, title, level, description, why_it_matters, relates_to_summary, key_terms,
                                     interview_questions, est_minutes, market_weight, practice, priority, interview_first, rank)
                values (cast(:r as uuid), cast(:mid as uuid), :slug, :title, :level, :description, :why_it_matters, :relates_to,
                        cast(:key_terms as text[]), cast(:qs as jsonb), :est_minutes, :weight, cast(:practice_json as jsonb), :priority,
                        :interview_first, :rank)
                on conflict (roadmap_id, slug) do update set
                    module_id = excluded.module_id, title = excluded.title, level = excluded.level, description = excluded.description,
                    why_it_matters = excluded.why_it_matters, relates_to_summary = excluded.relates_to_summary, key_terms = excluded.key_terms,
                    interview_questions = excluded.interview_questions, est_minutes = excluded.est_minutes,
                    market_weight = excluded.market_weight, practice = excluded.practice, priority = excluded.priority,
                    interview_first = excluded.interview_first, rank = excluded.rank, removed_at = null"""),
        [{**r, "mid": module_ids[c["module"]], "qs": json.dumps(c["questions"], ensure_ascii=False),
          "practice_json": json.dumps(c["practice"], ensure_ascii=False),
          **{k: c[k] for k in ("slug", "title", "level", "description", "why_it_matters", "relates_to", "key_terms", "est_minutes", "weight",
                               "priority", "interview_first", "rank")}} for c in desired.concepts])
    await session.execute(
        text("""update concepts set removed_at = now()
                where roadmap_id = cast(:r as uuid) and removed_at is null and slug <> all(cast(:slugs as text[]))"""),
        {**r, "slugs": [c["slug"] for c in desired.concepts]})
    ids = {slug: str(i) for slug, i in await session.execute(text("select slug, id from concepts where roadmap_id = cast(:r as uuid)"), r)}

    await session.execute(text("delete from concept_edges where roadmap_id = cast(:r as uuid)"), r)
    if desired.edges:
        await session.execute(
            text("""insert into concept_edges (roadmap_id, source_id, target_id, kind)
                    values (cast(:r as uuid), cast(:s as uuid), cast(:t as uuid), :kind)"""),
            [{**r, "s": ids[s], "t": ids[t], "kind": kind} for s, t, kind in desired.edges])

    by_slug = {c["slug"]: c for c in desired.concepts}
    await session.execute(text("delete from path_steps where roadmap_id = cast(:r as uuid)"), r)
    await session.execute(
        text("""insert into path_steps (roadmap_id, position, concept_id, chosen_segments, gap, why_next, built_at)
                values (cast(:r as uuid), :pos, cast(:c as uuid), cast(:s as jsonb), :gap, :why, now())"""),
        [{**r, "pos": i, "c": ids[slug], "s": json.dumps(by_slug[slug]["resources"], ensure_ascii=False),
          "gap": not any(x["kind"] == "curated_video" for x in by_slug[slug]["resources"]), "why": by_slug[slug]["why_next"]}
         for i, slug in enumerate(desired.order, 1)])


# ---------- public or private ----------
# "Public" is the same flag the sample uses (`is_sample`): anybody may read it, nobody may change it, each signed-in learner ticks for themselves.

@dataclass
class Audience:
    """What the importer shows before it makes a curated roadmap public or private again. Counts only: never who ticked."""
    roadmap_id: str
    title: str
    public: bool
    modules: int
    concepts: int
    others_ticking: int          # learners other than the owner with at least one concept ticked


async def audience(session: AsyncSession, roadmap_id: str) -> Audience:
    row = (await session.execute(
        text("""select r.title, r.is_sample,
                       (select count(distinct c.module_id) from concepts c where c.roadmap_id = r.id and c.removed_at is null) as modules,
                       (select count(*) from concepts c where c.roadmap_id = r.id and c.removed_at is null) as concepts,
                       (select count(distinct g.user_id) from progress g
                         where g.roadmap_id = r.id and g.user_id <> r.user_id and g.status = 'done') as others
                from roadmaps r where r.id = cast(:r as uuid) and r.origin = 'curated'"""), {"r": roadmap_id})).mappings().first()
    if row is None:
        raise ImportRefused(f"There is no curated roadmap with the id {roadmap_id}.")
    return Audience(roadmap_id=roadmap_id, title=row["title"], public=bool(row["is_sample"]), modules=int(row["modules"]),
                    concepts=int(row["concepts"]), others_ticking=int(row["others"]))


async def set_public(session: AsyncSession, roadmap_id: str, public: bool) -> None:
    """Changes the flag and nothing else: no tick, concept or version is touched, so it can be switched back and forth."""
    updated = await session.execute(
        text("update roadmaps set is_sample = :p where id = cast(:r as uuid) and origin = 'curated'"), {"r": roadmap_id, "p": public})
    if updated.rowcount != 1:
        raise ImportRefused("Only a curated roadmap can be made public or private.")


# ---------- the three things the importer does (the caller holds one transaction around each) ----------

def desired_of(file: dict) -> Desired:
    return build_desired(file["roadmap"], file["videos"])


async def preview(session: AsyncSession, roadmap_id: str | None, desired: Desired) -> tuple[State, Changes]:
    """What importing `desired` into this roadmap (None = a new one) would do. Reads only."""
    state = await load_state(session, roadmap_id) if roadmap_id else State()
    old = desired_of(state.file) if state.file else None
    return state, compare(old, desired, state.visible, state.removed, state.modules)


async def apply_import(session: AsyncSession, roadmap_id: str | None, owner_id: str | None, file: dict, *, seen_version: int) -> tuple[str, int]:
    """Write a new file: (roadmap id, its version). `seen_version` is what the preview was made from; if it changed meanwhile, nothing is written."""
    desired = desired_of(file)
    if roadmap_id is None:
        if not owner_id:
            raise ImportRefused("A new roadmap needs an owner.")
        roadmap_id, shown = await create_roadmap(session, owner_id, desired), 0
    else:
        shown = (await load_state(session, roadmap_id, lock=True, with_file=False)).version
    if shown != seen_version:
        raise ImportRefused("The roadmap changed after the preview. Run the command again.")
    version = await save_file(session, roadmap_id, shown, file)
    await write_roadmap(session, roadmap_id, desired, version)
    return roadmap_id, version


async def go_back(session: AsyncSession, roadmap_id: str, *, seen_version: int) -> int:
    """Show the file imported before the current one. Nothing is deleted; returns its version."""
    state = await load_state(session, roadmap_id, lock=True, with_file=False)
    if state.version != seen_version:
        raise ImportRefused("The roadmap changed after the preview. Run the command again.")
    before = await version_before(session, roadmap_id, state.version)
    if before is None:
        raise ImportRefused("There is no earlier version to go back to.")
    await write_roadmap(session, roadmap_id, desired_of(await load_file(session, roadmap_id, before)), before)
    return before
