"""
curated_view.py - turns stored rows of a curated roadmap into what its screens show (pure functions).

Why this file exists: the grouping into stages and the reading of what a step holds are decisions worth testing without a database.
- A stage or module with no shown concept is left out: that happens when a later import hid all of its concepts.
- Times are only what is certain: the running time of the chosen videos. How long an article takes is not known, and the label says so.
"""
from app.schemas.curated_view import CuratedExtra, CuratedSegment, CuratedStep, OverviewModule, OverviewStage
from app.schemas.path import VideoInfo


def overview_stages(plan: dict, modules: list[dict], concepts: list[dict]) -> list[OverviewStage]:
    """`modules` rows: id, title, position, stage_slug. `concepts` rows (shown ones only): id, module_id."""
    held: dict = {}
    for concept in concepts:
        held.setdefault(concept["module_id"], []).append(concept["id"])
    by_stage: dict[str, list[OverviewModule]] = {}
    for module in sorted(modules, key=lambda m: m["position"]):
        if module["id"] in held:
            by_stage.setdefault(module["stage_slug"], []).append(
                OverviewModule(id=module["id"], title=module["title"], position=module["position"], concept_ids=held[module["id"]]))
    return [OverviewStage(id=s["id"], title=s["title"], modules=by_stage[s["id"]]) for s in plan.get("stages", []) if s["id"] in by_stage]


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
