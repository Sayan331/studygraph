"""
core_repo.py - the database side of subject cores: publish, withdraw, read, and copy one into a roadmap. No migration: cores live in `field_maps`.

Why this file exists:
- A published core is one row per version (key "subject/version"). A version is never rewritten: publishing adds the next one, and withdrawing only
  marks rows, so going back is one command and every copy already made keeps working.
- `publish` is the only way a core gets into the database. It takes a core FILE and checks it again here, so nothing unchecked can be stored. It is
  called by scripts/subject_core.py alone: the API has no route for it, and nothing reads a learner's roadmap to make a core.
- Copying is plain SQL from the stored core: no model, no YouTube, no web search.

No function here commits: the caller puts each action in ONE transaction, so it happens completely or not at all.
"""
import json
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms import core_check, core_match
from app.algorithms.core_copy import Copy, Earlier, build_copy, shared_topics
from app.ingestion.embedder import Embedder
from app.limits import get_limits
from app.schemas.cores import CoreFile, PublishedCore
from app.settings import get_settings


class CoreRefused(Exception):
    """Nothing was changed; the message says why."""


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


# ---------------------------------------------------------------- reading

async def stored_versions(session: AsyncSession, subject: str | None = None) -> list[PublishedCore]:
    """Every stored version (of one subject), oldest first."""
    rows = await session.execute(
        text("""select map from field_maps where map->>'kind' = 'core' and (cast(:s as text) is null or map->>'subject' = :s)
                order by map->>'subject', (map->>'version')::int"""), {"s": subject})
    return [PublishedCore.model_validate(_json(row[0])) for row in rows]


async def current_cores(session: AsyncSession) -> dict[str, PublishedCore]:
    """What a new roadmap would get: per subject, the newest version that is not withdrawn."""
    return {c.subject: c for c in await stored_versions(session) if c.state == "published"}


async def load_version(session: AsyncSession, subject: str, version: int) -> PublishedCore | None:
    return next((c for c in await stored_versions(session, subject) if c.version == version), None)


async def find_cores(session: AsyncSession, subjects: list[str], embedder: Embedder) -> list[core_match.Match]:
    """For each name: is it one with a prepared core? "matched": yes. "unsure": ask the learner; with no answer, plan it separately. Code
    decides, with the free local embedding model; no language model is asked. Always "none" while the switch is off."""
    nothing = [core_match.Match("none") for _ in subjects]
    if not get_settings().subject_cores or not subjects:
        return nothing
    cores = [(name, published.core.accepted_names) for name, published in (await current_cores(session)).items()]
    names = [name for _, accepted in cores for name in accepted]
    if not names:
        return nothing
    vectors = await embedder.embed([*subjects, *names])          # length 1, so the dot product is the cosine
    out = []
    for subject, vector in zip(subjects, vectors):
        closeness = {name: sum(a * b for a, b in zip(vector, other)) for name, other in zip(names, vectors[len(subjects):])}
        out.append(core_match.match(subject, cores, closeness, unsure_at=get_limits().cores.unsure_similarity))
    return out


async def find_core(session: AsyncSession, subject: str, embedder: Embedder) -> core_match.Match:
    """`find_cores` for one name."""
    return (await find_cores(session, [subject], embedder))[0]


# ---------------------------------------------------------------- publishing (only scripts/subject_core.py calls these)

def _months_after(day: date, months: int) -> date:
    year, month = divmod(day.month - 1 + months, 12)
    return date(day.year + year, month + 1, min(day.day, 28))


def publish_problems(core: CoreFile, current: dict[str, PublishedCore], similarity: dict[tuple[str, str, str], float],
                     *, private_terms: list[str]) -> list[str]:
    """Why this core may not be published: the file's own problems, a name another subject uses, pairs of topics nobody has decided."""
    limits = get_limits()
    out = core_check.problems(core, must_share=limits.planner.must_know_share, private_terms=private_terms)
    others = [c.core for subject, c in current.items() if subject != core.subject]
    mine = {core_match.name_key(name) for name in core.accepted_names}
    for other in others:
        clash = sorted(mine & {core_match.name_key(name) for name in other.accepted_names})
        if clash:
            out.append(f"These names already belong to the core '{other.subject}': {clash}. A name belongs to one core only.")
    for pair in core_match.overlap_candidates(core, others, similarity, at=limits.cores.overlap_similarity):
        out.append(f"'{pair.title}' looks like '{pair.their_title}' of the core '{pair.subject}' ({pair.similarity:.2f}): put the pair in "
                   f"same_as or in kept_apart (topic '{pair.topic}', their_topic '{pair.their_topic}').")
    return out


async def publish(session: AsyncSession, core: CoreFile, *, similarity: dict[tuple[str, str, str], float], private_terms: list[str],
                  today: date) -> int:
    """Store the next version of this subject's core and return its number. Refuses a core with any problem."""
    await session.execute(text("select pg_advisory_xact_lock(hashtext('studygraph-core-publish'))"))
    found = publish_problems(core, await current_cores(session), similarity, private_terms=private_terms)
    if found:
        raise CoreRefused("Not published:\n" + "\n".join(f"- {p}" for p in found))
    version = max((c.version for c in await stored_versions(session, core.subject)), default=0) + 1
    months = get_limits().cores.check_months_stable if core.stability == "stable" else get_limits().cores.check_months_fast
    published = PublishedCore(subject=core.subject, version=version, published_on=today, check_again=_months_after(today, months), core=core)
    await session.execute(text("insert into field_maps (topic_key, map) values (:k, cast(:m as jsonb))"),
                          {"k": f"{core.subject}/{version}", "m": published.model_dump_json()})
    return version


async def withdraw(session: AsyncSession, subject: str, version: int | None = None) -> list[int]:
    """Stop new copies: of every version, or of one (the newest earlier version then counts again). Returns the versions marked."""
    marked = [c.version for c in await stored_versions(session, subject) if c.state == "published" and version in (None, c.version)]
    if not marked:
        raise CoreRefused(f"There is no published version of '{subject}'" + (f" with the number {version}." if version else "."))
    for number in marked:
        await session.execute(text("update field_maps set map = jsonb_set(map, '{state}', '\"withdrawn\"') where topic_key = :k"),
                              {"k": f"{subject}/{number}"})
    return marked


# ---------------------------------------------------------------- copying into a roadmap (no route calls this yet)

@dataclass
class Copied:
    roadmap_id: str
    subject: str
    version: int
    modules: int
    concepts: int
    shared: dict[str, str]                             # topics an earlier stage already teaches


async def copy_core(session: AsyncSession, user_id: str, subject: str, roadmap_id: UUID | None = None) -> Copied:
    """Add the current core of `subject` as a stage: of a new roadmap, or (`roadmap_id`) after the stages of one this learner already has from
    cores. Refuses when the switch is off."""
    if not get_settings().subject_cores:
        raise CoreRefused("Subject cores are not switched on (SUBJECT_CORES).")
    published = (await current_cores(session)).get(subject)
    if published is None:
        raise CoreRefused(f"There is no published core of '{subject}'.")
    core, version = published.core, published.version

    if roadmap_id is None:
        rid, stages = str(uuid4()), []
        await session.execute(
            text("""insert into roadmaps (id, user_id, title, topics, status, intake)
                    values (cast(:r as uuid), cast(:u as uuid), :t, cast(:topics as text[]), 'ready', cast(:i as jsonb))"""),
            {"r": rid, "u": user_id, "t": core.title, "topics": [core.title], "i": json.dumps({"topics": [core.title]})})
    else:
        rid = str(roadmap_id)
        owned = (await session.execute(
            text("""select 1 from roadmaps where id = cast(:r as uuid) and user_id = cast(:u as uuid) and not is_sample
                    and origin = 'generated' and title <> '' for update"""), {"r": rid, "u": user_id})).first()
        if owned is None:
            raise CoreRefused("A core can only be added to a roadmap of your own that is not public, curated or deleted.")
        stages = list((await session.execute(
            text("select slug, plan from roadmap_stages where roadmap_id = cast(:r as uuid) order by position"), {"r": rid})).mappings())
        if not stages and (await session.execute(text("select 1 from modules where roadmap_id = cast(:r as uuid) limit 1"),
                                                 {"r": rid})).first():
            raise CoreRefused("This roadmap was not built from cores, so a core cannot be added to it.")
        if any(s["slug"] == subject for s in stages):
            raise CoreRefused(f"This roadmap already has '{subject}'.")
    r = {"r": rid}

    existing = (await session.execute(text("select slug, id, title from concepts where roadmap_id = cast(:r as uuid)"), r)).all()
    ids = {slug: str(i) for slug, i, _ in existing}
    earlier = []
    for stage in stages:
        plan = _json(stage["plan"])
        stored = await load_version(session, plan["core"]["subject"], plan["core"]["version"]) if "core" in plan else None
        if stored:
            earlier.append(Earlier(stored.core, {item["topic"]: item["with"] for item in plan.get("shared", [])}))
    titles = {core_match.name_key(title): slug for slug, _, title in existing}
    copy = build_copy(core, version=version, shared=shared_topics(core, earlier, set(ids)), titles_before=titles)
    await _write(session, rid, core, version, copy, ids, position=len(stages) + 1)
    return Copied(rid, subject, version, len(copy.modules), len(copy.concepts), copy.shared)


async def _write(session: AsyncSession, rid: str, core: CoreFile, version: int, copy: Copy, ids: dict[str, str], *, position: int) -> None:
    r = {"r": rid}
    plan = {"core": {"subject": core.subject, "version": version}, "outcome": core.outcome,
            "project": core.project.model_dump(mode="json") if core.project else None,
            "shared": [{"topic": topic, "with": slug} for topic, slug in copy.shared.items()]}
    await session.execute(
        text("""insert into roadmap_stages (roadmap_id, slug, title, position, state, plan)
                values (cast(:r as uuid), :slug, :title, :position, 'ready', cast(:plan as jsonb))"""),
        {**r, "slug": core.subject, "title": core.title, "position": position, "plan": json.dumps(plan, ensure_ascii=False)})

    last = (await session.execute(text("select coalesce(max(position), 0) from modules where roadmap_id = cast(:r as uuid)"), r)).scalar()
    module_ids = {}
    for i, module in enumerate(copy.modules, 1):
        module_ids[module["slug"]] = str((await session.execute(
            text("""insert into modules (roadmap_id, slug, title, stage_slug, position, resolved)
                    values (cast(:r as uuid), :slug, :title, :stage, :position, :resolved) returning id"""),
            {**r, "slug": module["slug"], "title": module["title"], "stage": core.subject, "position": last + i,
             "resolved": module["prepared"]})).scalar())

    for concept in copy.concepts:
        ids[concept["slug"]] = str((await session.execute(
            text("""insert into concepts (roadmap_id, module_id, slug, title, level, description, why_it_matters, relates_to_summary,
                                          key_terms, interview_questions, est_minutes, market_weight, practice, priority, interview_first, rank)
                    values (cast(:r as uuid), cast(:mid as uuid), :slug, :title, :level, :description, :why_it_matters, :relates_to,
                            cast(:key_terms as text[]), cast(:qs as jsonb), :est_minutes, :weight, cast(:practice_json as jsonb),
                            :priority, :interview_first, :rank) returning id"""),
            {**r, "mid": module_ids[concept["module"]], "qs": json.dumps(concept["questions"], ensure_ascii=False),
             "practice_json": json.dumps(concept["practice"], ensure_ascii=False),
             **{k: concept[k] for k in ("slug", "title", "level", "description", "why_it_matters", "relates_to", "key_terms",
                                        "est_minutes", "weight", "priority", "interview_first", "rank")}})).scalar())

    if copy.edges:
        await session.execute(
            text("""insert into concept_edges (roadmap_id, source_id, target_id, kind)
                    values (cast(:r as uuid), cast(:s as uuid), cast(:t as uuid), :kind) on conflict do nothing"""),
            [{**r, "s": ids[s], "t": ids[t], "kind": kind} for s, t, kind in copy.edges])

    start = (await session.execute(text("select coalesce(max(position), 0) from path_steps where roadmap_id = cast(:r as uuid)"), r)).scalar()
    await session.execute(
        text("""insert into path_steps (roadmap_id, position, concept_id, segments, chosen_segments, gap, why_next, built_at)
                values (cast(:r as uuid), :pos, cast(:c as uuid), cast(:segments as jsonb), cast(:chosen as jsonb), :gap, :why,
                        case when cast(:built as boolean) then now() end)"""),
        [{**r, "pos": start + i, "c": ids[s["slug"]], "segments": json.dumps(s["segments"]),
          "chosen": json.dumps(s["chosen"], ensure_ascii=False), "gap": s["gap"], "why": s["why_next"], "built": s["built"]}
         for i, s in enumerate(copy.steps, 1)])
