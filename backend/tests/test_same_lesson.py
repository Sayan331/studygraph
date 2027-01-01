"""Joining topics of one subject that are the same lesson: what is merged, what is kept, and where the links, marks and hours go."""
import logging

import pytest

from app.algorithms import plan_editor, planner
from app.algorithms.toposort import topological_order
from app.llm import gateway
from app.schemas.planner import SameLesson, SameLessons
from tests.test_plan_editor import LIMITS, apply, check_no_circle, edit, ids, plan, same, vectors
from tests.test_planner_pipeline import make, small_requests  # noqa: F401  (pytest fixture)

MINUTES = {"core": 45, "foundation": 30, "advanced": 60}


def join(areas, *answers, add: str = "") -> plan_editor.Joined:
    """answers: (first, second, keep) in the order they are asked; keep "" means not the same lesson."""
    pairs = [(first, second, 0.9) for first, second, _ in answers]
    reply = SameLessons(pairs=[SameLesson(n=n, keep=keep, add=add) for n, (_, _, keep) in enumerate(answers, start=1)])
    done = plan_editor.merge_same_lessons(areas, pairs, reply, LIMITS)
    check_no_circle(areas)
    return done


def topic(areas, topic_id: str):
    return next(t for t in planner.topics_of(areas) if t.id == topic_id)


def study_order(areas) -> list[str]:
    topics = planner.topics_of(areas)
    position = {t.id: n for n, t in enumerate(topics)}
    return topological_order(list(position), [(n, t.id) for t in topics for n in t.needs], priority=lambda i: (position[i],))


def by_editor(areas, keep: str, drop: str):
    apply(areas, edit(repeats=[same(keep, drop)]), (keep, drop))


def by_question(areas, keep: str, drop: str):
    join(areas, (*sorted((keep, drop)), keep))


BOTH_PATHS = pytest.mark.parametrize("merge", [by_editor, by_question])


@BOTH_PATHS
def test_what_the_removed_topic_needed_is_now_needed_by_the_kept_one(merge):
    areas = plan(6, needs={"t004": ["t002"]})
    merge(areas, "t003", "t004")
    assert topic(areas, "t003").needs == ["t002"]


@BOTH_PATHS
def test_a_kept_topic_that_stood_later_moves_before_the_ones_that_need_it(merge):
    areas = plan(6, needs={"t002": ["t001"]})
    merge(areas, "t004", "t001")                                    # t002 needed t001, which is now t004, further down
    assert topic(areas, "t002").needs == ["t004"]
    assert ids(areas) == ["t003", "t004", "t002", "t005", "t006"]    # only what had to move has moved


@BOTH_PATHS
def test_a_merge_that_would_make_two_topics_need_each_other_keeps_both(merge):
    areas = plan(6, needs={"t002": ["t001"], "t003": ["t002"]})
    merge(areas, "t001", "t003")
    assert len(ids(areas)) == 6 and topic(areas, "t002").needs == ["t001"] and topic(areas, "t003").needs == ["t002"]


def test_a_direct_link_between_the_two_is_not_a_circle():
    areas = plan(6, needs={"t003": ["t002"]})
    join(areas, ("t002", "t003", "t002"))
    assert "t003" not in ids(areas) and topic(areas, "t002").needs == []


@pytest.mark.parametrize("first_into_second", [True, False])
def test_a_chain_ends_all_at_the_last_topic(first_into_second):
    areas = plan(10, needs={"t004": ["t001"], "t005": ["t002"], "t002": ["t007"]})
    chain = [("t001", "t002", "t002"), ("t002", "t003", "t003")]
    done = join(areas, *(chain if first_into_second else chain[::-1]), add="a small extra")
    assert [i for i in ("t001", "t002", "t003") if i in ids(areas)] == ["t003"]
    assert topic(areas, "t004").needs == ["t003"] and topic(areas, "t005").needs == ["t003"] and topic(areas, "t003").needs == ["t007"]
    assert done.now("t001") == done.now("t002") == "t003" and {m["into_id"] for m in done.merges} == {"t003"}
    assert topic(areas, "t003").line.endswith("Also covers: a small extra.")


def test_what_two_removed_topics_add_is_all_kept():
    areas = plan(10)
    reply = SameLessons(pairs=[SameLesson(n=1, keep="t001", add="spoke tension"), SameLesson(n=2, keep="t001", add="rim wear.")])
    plan_editor.merge_same_lessons(areas, [("t001", "t002", 0.9), ("t001", "t003", 0.9)], reply, LIMITS)
    assert topic(areas, "t001").line == "Explain this part of a bicycle well. Also covers: spoke tension; rim wear."


@pytest.mark.parametrize("keep_mark,drop_mark,expected", [("optional", "must", "must"), ("optional", "good", "good"),
                                                          ("good", "must", "must"), ("must", "good", "must"), ("optional", "optional", "optional")])
def test_the_kept_topic_takes_the_higher_mark(keep_mark, drop_mark, expected):
    areas = plan(6)
    for topic_id, name, rank in (("t001", keep_mark, 5), ("t002", drop_mark, 2)):
        t = topic(areas, topic_id)
        t.must_know, t.needed_first, t.rank = name == "must", name == "good", rank
    done = join(areas, ("t001", "t002", "t001"))
    assert plan_editor.mark(topic(areas, "t001")) == expected == done.merges[0]["mark"] and topic(areas, "t001").rank == 2


def test_the_hours_are_those_of_the_topics_that_are_left():
    areas = plan(6)
    before = planner.planned_minutes(areas, MINUTES)
    join(areas, ("t001", "t002", "t001"), ("t003", "t004", "t003"))
    assert planner.planned_minutes(areas, MINUTES) == before - 2 * MINUTES["core"]


@pytest.mark.parametrize("keep", ["t999", "t005", "Part b", " "])
def test_an_unknown_topic_or_no_topic_keeps_both(keep):
    areas = plan(6)
    done = join(areas, ("t001", "t002", keep))
    assert len(ids(areas)) == 6 and done.merges == []


def test_two_different_answers_for_one_pair_or_none_keep_both():
    areas = plan(8)
    pairs = [("t001", "t002", 0.9), ("t003", "t004", 0.9)]
    reply = SameLessons(pairs=[SameLesson(n=1, keep="t001", add=""), SameLesson(n=1, keep="t002", add=""), SameLesson(n=7, keep="t003", add="")])
    done = plan_editor.merge_same_lessons(areas, pairs, reply, LIMITS)
    assert len(ids(areas)) == 8 and done.merges == [] and len(done.refused) == 2 and all("no clear answer" in r for r in done.refused)


def test_a_summary_that_could_not_hold_everything_keeps_both():
    areas = plan(6)
    done = join(areas, ("t001", "t002", "t001"), add="x" * planner.SUMMARY_CHARS)
    assert len(ids(areas)) == 6 and "too long" in done.refused[0]


def test_only_topics_of_one_area_that_are_alike_enough_are_asked_about():
    areas = plan(3, 3)
    alike = vectors(areas, ("t001", "t002", "t004"))
    assert plan_editor.nearest_pairs(areas, alike, nearest=2, at_least=0.79) == [("t001", "t002", 1.0)]


def test_a_request_that_keeps_failing_leaves_the_plan_unmerged_and_uses_no_other_model(monkeypatch, caplog):
    db, model = make(monkeypatch)
    db.run()
    whole = len(db.graph.concepts)
    db, model = make(monkeypatch)
    model.script = lambda step, _user: "unavailable" if step == "same" else None
    with caplog.at_level(logging.WARNING, logger="studygraph.planner"):
        db.run()
    asked = model.calls("same")
    assert db.job["status"] == "done" and len(db.graph.concepts) == whole and "same_lesson" not in db.plan
    assert len(asked) > 1 and {r["model"] for r in asked} == {gateway.load_models()["gemini"]["cheap"]}
    assert db.plan["result"]["same_lesson"]["failed"] == "unavailable" and "were not joined" in caplog.text


def test_a_wrong_key_at_this_step_still_pauses_the_job(monkeypatch):
    db, model = make(monkeypatch)
    model.script = lambda step, _user: "auth" if step == "same" else None
    db.run()
    assert db.job["status"] == "needs_key" and "result" not in db.plan
