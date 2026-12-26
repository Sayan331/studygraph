"""
test_curated_view.py - what a curated roadmap's screens are built from: the grouping into stages and one study step (no database).

The SQL itself (who may read, one stage at a time, links across stages) is proved on the real database, rolled back, by
`python -m scripts.smoke_curated_db`.
"""
from uuid import uuid4

from app.algorithms.curated_view import curated_step, overview_stages

PLAN = {"stages": [{"id": "one", "title": "Stage one"}, {"id": "two", "title": "Stage two"}, {"id": "three", "title": "Stage three"}]}


def module(stage: str, position: int) -> dict:
    return {"id": uuid4(), "title": f"Module {position}", "position": position, "stage_slug": stage}


def test_stages_follow_the_file_and_hidden_modules_and_stages_are_left_out():
    first, hidden, later, third = module("two", 1), module("two", 2), module("one", 3), module("three", 4)
    concepts = [{"id": uuid4(), "module_id": m["id"]} for m in (first, first, later)]
    stages = overview_stages(PLAN, [third, later, hidden, first], concepts)
    assert [(s.id, [(m.title, len(m.concept_ids)) for m in s.modules]) for s in stages] == [("one", [("Module 3", 1)]), ("two", [("Module 1", 2)])]


def row(**extra) -> dict:
    return {"position": 3, "concept_id": uuid4(), "slug": "c", "title": "C", "module_id": uuid4(), "level": "core", "est_minutes": None,
            "why_next": None, **extra}


def video(youtube_id: str, start: int, end: int, role: str = "primary", **extra) -> dict:
    return {"kind": "curated_video", "youtube_id": youtube_id, "title": "T", "channel": "Ch", "duration_s": 900, "role": role, "start_s": start,
            "end_s": end, "summary": "S.", **extra}


ARTICLE = {"kind": "article", "title": "A", "url": "https://example.org/a", "domain": "example.org", "section": "", "summary": "S.", "source": "curated"}


def test_a_step_counts_only_the_videos_running_time_and_says_articles_are_not_counted():
    step = curated_step(row(), [video("vid00000001", 60, 360), video("vid00000002", 0, 90, "follow_up", whole=True), ARTICLE], done=True)
    assert (step.time_label, step.watch_minutes, step.time_note) == ("7 min of video", 6.5, "Video running time. Article reading is not counted.")
    assert [(s.ref, s.whole) for s in step.segments] == [("vid00000001:60-360", False), ("vid00000002:0-90", True)]
    assert step.videos["vid00000001"].channel_title == "Ch" and step.done and not step.gap and step.built and step.why_next == ""
    assert not {"score", "coverage"} & set(step.segments[0].model_dump())            # nothing was judged, so nothing is invented


def test_a_step_with_nothing_chosen_or_only_reading_has_no_invented_time():
    nothing = curated_step(row(), [], done=False)
    assert (nothing.time_label, nothing.time_note, nothing.gap, nothing.segments, nothing.fallback) == ("", "", True, [], [])
    reading = curated_step(row(), [ARTICLE, {"kind": "note", "title": "Written for this roadmap", "summary": "N.", "source": "curated"}], done=False)
    assert (reading.time_label, reading.time_note, [f.kind for f in reading.fallback]) == ("", "Article reading is not counted.", ["article", "note"])
