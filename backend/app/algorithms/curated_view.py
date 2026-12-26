"""
curated_view.py - turns stored rows of a curated roadmap into what its screens show (pure functions).

Why this file exists: the grouping into stages and the reading of what a step holds are decisions worth testing without a database.
- A stage or module with no shown concept is left out: that happens when a later import hid all of its concepts.
- Times are only what is certain: the running time of the chosen videos and the file's practice minutes, counted the same way as in the checker's
  report (curated_check.hours). How long an article takes is not known, and the screens say so.
"""
from app.schemas.curated_view import CuratedExtra, CuratedSegment, CuratedStep, OverviewModule, OverviewStage, StudyTime
from app.schemas.path import VideoInfo


def study_time(concepts: list[dict], project_minutes: int = 0) -> StudyTime:
    """`concepts` rows: `items` (the stored videos, articles and note) and `practice`. A stretch of video used twice counts once."""
    spans: dict[str, list[tuple[int, int]]] = {}
    articles, practice = 0, project_minutes
    for concept in concepts:
        practice += sum(p["minutes"] for p in concept["practice"])
        for item in concept["items"]:
            if item["kind"] == "curated_video":
                spans.setdefault(item["youtube_id"], []).append((item["start_s"], item["end_s"]))
            articles += item["kind"] == "article"
    seconds = 0
    for parts in spans.values():
        reached = 0
        for first, last in sorted(parts):
            seconds += max(0, last - max(first, reached))
            reached = max(reached, last)
    return StudyTime(video_minutes=int(seconds / 60 + 0.5), practice_minutes=practice, articles=articles)


def overview_stages(plan: dict, modules: list[dict], concepts: list[dict]) -> list[OverviewStage]:
    """`modules` rows: id, title, position, stage_slug. `concepts` rows (shown ones only): id, module_id, interview_first, practice, items."""
    held: dict = {}
    for concept in concepts:
        held.setdefault(concept["module_id"], []).append(concept)
    by_stage: dict[str, list[dict]] = {}
    for module in sorted(modules, key=lambda m: m["position"]):
        if module["id"] in held:
            by_stage.setdefault(module["stage_slug"], []).append(module)

    stages = []
    for stage in plan.get("stages", []):
        in_stage = by_stage.get(stage["id"])
        if not in_stage:
            continue
        inside = [c for m in in_stage for c in held[m["id"]]]
        project = stage.get("project")
        stages.append(OverviewStage(
            id=stage["id"], title=stage["title"], outcome=stage.get("outcome", ""), author_hours=stage.get("author_hours"), project=project,
            time=study_time(inside, project["minutes"] if project else 0),
            interview_time=study_time([c for c in inside if c["interview_first"]]),
            modules=[OverviewModule(id=m["id"], title=m["title"], position=m["position"], concept_ids=[c["id"] for c in held[m["id"]]],
                                    interview_ids=[c["id"] for c in held[m["id"]] if c["interview_first"]]) for m in in_stage]))
    return stages


def curated_step(row: dict, items: list[dict], done: bool) -> CuratedStep:
    """One path step from its stored row (position, concept_id, slug, title, module_id, level, est_minutes, why_next) and `chosen_segments`."""
    videos = [i for i in items if i["kind"] == "curated_video"]
    extras = [i for i in items if i["kind"] in ("article", "note")]
    segments = [CuratedSegment(youtube_id=v["youtube_id"], start_s=v["start_s"], end_s=v["end_s"], role=v["role"],
                               ref=f"{v['youtube_id']}:{v['start_s']}-{v['end_s']}", summary=v["summary"], whole=v.get("whole", False))
                for v in videos]
    seconds = sum(s.end_s - s.start_s for s in segments)
    minutes = max(1, int(seconds / 60 + 0.5)) if seconds > 0 else 0
    has_article = any(e["kind"] == "article" for e in extras)
    notes = []
    if minutes:
        notes.append("Video running time.")
    if has_article:
        notes.append("Article reading is not counted.")
    return CuratedStep(
        position=row["position"], concept_id=row["concept_id"], concept_slug=row["slug"], concept_title=row["title"],
        module_id=row["module_id"], level=row["level"], est_minutes=row["est_minutes"], gap=not segments, done=done,
        why_next=row["why_next"] or "", watch_minutes=round(seconds / 60, 1), study_minutes=minutes,
        time_label=f"{minutes} min of video" if minutes else "", time_note=" ".join(notes), segments=segments,
        fallback=[CuratedExtra(kind=e["kind"], title=e["title"], url=e.get("url", ""), domain=e.get("domain", ""),
                               section=e.get("section", ""), summary=e.get("summary", "")) for e in extras],
        videos={v["youtube_id"]: VideoInfo(youtube_id=v["youtube_id"], title=v["title"], channel_title=v.get("channel", ""),
                                           duration_s=v.get("duration_s")) for v in videos})
