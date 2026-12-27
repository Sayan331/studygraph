"""
path_repo.py - database reads and writes for the ordered study path. Raw SQL, same style as repo.py.

Why this file exists: keeps the path builder's SQL in one place. Needs migration 008 (`path_steps.chosen_segments`, `built_at`).
- `segments` (written by the resolver) are a concept's own best candidates: never touched here.
- `chosen_segments` (written here, also after a search for single concepts) are what the learner sees: primary + follow-ups, plus vetoed ones carrying `veto_reason`.
No transcript text is read or stored anywhere in this file.
"""
import json
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.algorithms.set_cover import shown_after_search
from app.algorithms.timing import study_time
from app.db import progress_repo
from app.db.repo import prepared_sql
from app.schemas.fallback import FallbackItem
from app.schemas.graph import Depth
from app.schemas.mapping import Segment
from app.schemas.path import CuratedSegment, PathSegment, PathStepView, PathView, VideoInfo
from app.schemas.profile import LearnerProfile


@dataclass
class StepInput:
    concept_id: str
    position: int
    slug: str
    title: str
    level: Depth
    description: str
    est_minutes: int | None
    candidates: list[Segment]
    resolved: bool                  # the resolver ran for this concept (it has candidates or was flagged a gap)
    fallback: list[FallbackItem] = field(default_factory=list)      # article/note items from the gap filler


@dataclass
class ModuleInput:
    title: str
    profile: LearnerProfile | None
    steps: list[StepInput]


@dataclass
class SavedStep:
    concept_id: str
    chosen: list[PathSegment]       # shown first (primary, follow-ups), then vetoed ones with veto_reason
    gap: bool
    why_next: str
    fallback: list[FallbackItem] = field(default_factory=list)      # only kept while the step has no video


def split_stored(items: list[dict]) -> tuple[list[dict], list[FallbackItem]]:
    """A stored list holds video segments (no `kind`, as written by the resolver and path builder; "curated_video" for the videos of a subject
    core, which a person chose) and, since the gap filler, article/note fallback items."""
    videos = [i for i in items if i.get("kind", "video") in ("video", "curated_video")]
    return videos, [FallbackItem.model_validate(i) for i in items if i.get("kind") in ("article", "note")]


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def load_module_input(session: AsyncSession, roadmap_id: str, user_id: str, module_id: str) -> ModuleInput | None:
    head = (await session.execute(
        text("""select m.title, (select profile from learner_profiles lp where lp.roadmap_id = r.id) as profile
                from modules m join roadmaps r on r.id = m.roadmap_id
                where m.id = cast(:m as uuid) and r.id = cast(:r as uuid) and r.user_id = cast(:u as uuid)"""),
        {"m": module_id, "r": roadmap_id, "u": user_id})).mappings().first()
    if head is None:
        return None
    rows = (await session.execute(
        text(f"""select p.concept_id, p.position, p.segments, p.gap, c.slug, c.title, c.level, c.description, c.est_minutes
                 from path_steps p join concepts c on c.id = p.concept_id
                 where p.roadmap_id = cast(:r as uuid) and c.module_id = cast(:m as uuid) and not {prepared_sql()} order by p.position"""),
        {"r": roadmap_id, "m": module_id})).mappings().all()
    steps = []
    for row in rows:
        stored, fallback = split_stored(_json(row["segments"]))
        candidates = [Segment.model_validate({k: v for k, v in item.items() if k in Segment.model_fields}) for item in stored]
        steps.append(StepInput(str(row["concept_id"]), row["position"], row["slug"], row["title"], row["level"], row["description"],
                               row["est_minutes"], candidates, resolved=bool(candidates) or bool(row["gap"]), fallback=fallback))
    profile = _json(head["profile"]) if head["profile"] else None
    return ModuleInput(head["title"], LearnerProfile.model_validate(profile) if profile else None, steps)


async def load_videos(session: AsyncSession, youtube_ids: list[str]) -> dict[str, VideoInfo]:
    if not youtube_ids:
        return {}
    rows = (await session.execute(
        text("select youtube_id, title, coalesce(channel_title, '') as channel_title, duration_s from resources where youtube_id = any(:ids)"),
        {"ids": list(youtube_ids)})).mappings().all()
    return {r["youtube_id"]: VideoInfo(**r) for r in rows}


async def save_steps(session: AsyncSession, roadmap_id: str, steps: list[SavedStep]) -> None:
    for step in steps:
        await session.execute(
            text("""update path_steps set chosen_segments = cast(:s as jsonb), gap = :gap, why_next = :why, built_at = now()
                    where roadmap_id = cast(:r as uuid) and concept_id = cast(:c as uuid)"""),
            {"s": json.dumps([s.model_dump() for s in step.chosen] + [f.model_dump() for f in step.fallback]), "gap": step.gap, "why": step.why_next, "r": roadmap_id, "c": step.concept_id})


async def show_found(session: AsyncSession, roadmap_id: str, concept_ids: set[str]) -> None:
    """After a search for some concepts (`fill_gaps`, "Find a video"): put what it saved into `chosen_segments`, the column the screens read.
    Without this the job succeeds and the learner sees nothing. `built_at` is left alone: a module that was never prepared stays so."""
    if not concept_ids:
        return
    rows = (await session.execute(
        text("""select p.concept_id, c.slug, p.segments, p.chosen_segments from path_steps p join concepts c on c.id = p.concept_id
                where p.roadmap_id = cast(:r as uuid) and p.concept_id = any(cast(:ids as uuid[]))"""),
        {"r": roadmap_id, "ids": sorted(concept_ids)})).mappings().all()
    for row in rows:
        shown = shown_after_search(row["slug"], _json(row["segments"]), _json(row["chosen_segments"]))
        if shown is None:
            continue
        gap = not any(i.get("kind", "video") == "video" and not i.get("veto_reason") for i in shown)
        await session.execute(
            text("""update path_steps set chosen_segments = cast(:s as jsonb), gap = :gap
                    where roadmap_id = cast(:r as uuid) and concept_id = :c"""),
            {"s": json.dumps(shown), "gap": gap, "r": roadmap_id, "c": row["concept_id"]})


def _shown_segment(item: dict) -> PathSegment | CuratedSegment:
    """A core's video was chosen by a person: it has no score or coverage, and none is invented."""
    if item.get("kind") != "curated_video":
        return PathSegment.model_validate(item)
    return CuratedSegment(youtube_id=item["youtube_id"], start_s=item["start_s"], end_s=item["end_s"], role=item["role"],
                          ref=f"{item['youtube_id']}:{item['start_s']}-{item['end_s']}", summary=item["summary"], whole=item.get("whole", False))


async def load_path(session: AsyncSession, roadmap_id: UUID, user_id: str | None, module_id: UUID | None = None,
                    *, skip_prepared: bool = False) -> PathView | None:
    """The whole path (or one module's) in study order, for the roadmap's owner or, for the public sample, for anybody (`user_id` None = anonymous).
    None if the roadmap does not exist, is someone else's, or is curated (served by its own screens). The `done` flags are always the VIEWER's own.
    `skip_prepared` leaves out steps copied from a subject core (the reviewer does not judge or change them)."""
    owner = (await session.execute(text("select 1 from roadmaps where id = cast(:r as uuid) and (user_id = cast(:u as uuid) or is_sample) and origin <> 'curated' and title <> ''"),
                                   {"r": str(roadmap_id), "u": user_id})).first()
    if owner is None:
        return None
    rows = (await session.execute(
        text(f"""select p.position, p.gap, p.why_next, p.chosen_segments, (p.built_at is not null) as built,
                       c.id as concept_id, c.slug, c.title, c.module_id, c.level, c.est_minutes,
                       jsonb_array_length(c.interview_questions) as questions,
                       exists (select 1 from progress g where g.user_id = cast(:u as uuid) and g.concept_id = c.id
                                                             and g.status = 'done' and g.segment_ref = '') as done
                from path_steps p join concepts c on c.id = p.concept_id
                where p.roadmap_id = cast(:r as uuid) and (cast(:m as uuid) is null or c.module_id = cast(:m as uuid))
                  and (not cast(:skip as boolean) or not {prepared_sql()})
                order by p.position"""),
        {"r": str(roadmap_id), "m": str(module_id) if module_id else None, "u": user_id, "skip": skip_prepared})).mappings().all()
    split = [split_stored(_json(row["chosen_segments"])) for row in rows]
    parsed = [[_shown_segment(item) for item in vids] for vids, _ in split]
    videos = await load_videos(session, sorted({s.youtube_id for segs in parsed for s in segs if isinstance(s, PathSegment)}))
    for vids, _ in split:                    # a core's videos carry their own title and channel: they are not in the shared video table
        videos.update({i["youtube_id"]: VideoInfo(youtube_id=i["youtube_id"], title=i["title"], channel_title=i.get("channel", ""),
                                                  duration_s=i.get("duration_s")) for i in vids if i.get("kind") == "curated_video"})
    steps = []
    for row, segs, (_, fallback) in zip(rows, parsed, split):
        vetoed = [s for s in segs if isinstance(s, PathSegment) and s.veto_reason]
        shown = [s for s in segs if s not in vetoed]
        watch = round(sum(s.end_s - s.start_s for s in shown) / 60, 1)
        time = study_time(level=row["level"], built=row["built"], watch_minutes=watch, questions=row["questions"],
                          note_words=sum(len(f.summary.split()) for f in fallback if f.kind == "note"),
                          has_article=any(f.kind == "article" for f in fallback))
        steps.append(PathStepView(
            position=row["position"], concept_id=row["concept_id"], concept_slug=row["slug"], concept_title=row["title"], module_id=row["module_id"], level=row["level"],
            est_minutes=row["est_minutes"], gap=row["gap"], built=row["built"], done=row["done"], why_next=row["why_next"],
            watch_minutes=watch, study_minutes=time.minutes, time_is_estimate=time.estimate, time_label=time.label, time_note=time.detail,
            segments=shown, vetoed_segments=vetoed, fallback=fallback,
            videos={s.youtube_id: videos[s.youtube_id] for s in segs if s.youtube_id in videos}))
    return PathView(roadmap_id=roadmap_id, steps=steps, progress=await progress_repo.load_summary(session, roadmap_id, user_id))
