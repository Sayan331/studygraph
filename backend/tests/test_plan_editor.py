"""
test_plan_editor.py - the limits code puts around the final editor's answer, with hand-written answers (bicycle repair). No model.

The meaning vectors are written by hand too: topics with the same vector are "alike 1.0", all others are at right angles.
"""
import pytest
from pydantic import ValidationError

from app.algorithms import plan_editor, planner
from app.limits import get_limits
from app.schemas.planner import Covered, Editor, MissingTopic, OffSubject, PlanArea, PlanTopic, Repeat, WrongNeed

LIMITS = get_limits().planner
LINE = "Explain this part of a bicycle well."
SIZE = 40


def named(number: int) -> str:
    """A name without digits, because numbers in names keep topics apart: 12 -> "Part bc"."""
    return "Part " + "".join("abcdefghij"[int(d)] for d in str(number))


def plan(*areas: int, needs: dict[str, list[str]] | None = None, starter: bool = False) -> list[PlanArea]:
    """plan(10, 10) -> two areas with topics t001..t010 and t011..t020. `starter`: the first area is one."""
    built, number = [], 0
    for a, count in enumerate(areas, start=1):
        topics = []
        for _ in range(count):
            number += 1
            topic_id = f"t{number:03d}"
            topics.append(PlanTopic(id=topic_id, name=named(number), line=LINE, level="core", type="concept",
                                    needs=list((needs or {}).get(topic_id, []))))
        kind = "starter" if starter and a == 1 else "subject"
        built.append(PlanArea(id=f"a{a}", name=f"Area {a}", line=LINE, kind=kind, topics=topics))
    return built


def vectors(areas: list[PlanArea], *alike: tuple[str, ...]) -> dict[str, list[float]]:
    """One direction per topic; the topics of each group in `alike` share one."""
    out = {}
    for n, t in enumerate(planner.topics_of(areas)):
        out[t.id] = [float(i == n) for i in range(SIZE * 3)]
    for group in alike:
        for topic_id in group[1:]:
            out[topic_id] = out[group[0]]
    return out


def edit(**lists) -> Editor:
    return Editor(**({"covered": [Covered(n=1, topics=[])], "repeats": [], "off_subject": [], "missing": [], "wrong_needs": []} | lists))


def same(keep: str, drop: str, line: str = "") -> Repeat:
    return Repeat(both="one lesson", keep=keep, drop=drop, line=line)


def off(topic_id: str) -> OffSubject:
    return OffSubject(why="another subject", id=topic_id)


def new(name: str, area: str = "a1", after: str = "", needs: list[str] | None = None, level: str = "core") -> MissingTopic:
    return MissingTopic(name=name, line=LINE, level=level, type="concept", area=area, after=after, needs=needs or [])


def apply(areas, answer, *alike, starter_limit: int = 5) -> plan_editor.Changes:
    changes = plan_editor.apply_editor(areas, answer, vectors(areas, *alike), LIMITS, starter_limit=starter_limit)
    check_no_circle(areas)
    return changes


def check_no_circle(areas) -> None:
    """Every prerequisite points to a topic that is present and earlier, so there can be no circle."""
    seen: set[str] = set()
    for t in planner.topics_of(areas):
        assert set(t.needs) <= seen, (t.id, t.needs)
        seen.add(t.id)


def ids(areas) -> list[str]:
    return [t.id for t in planner.topics_of(areas)]


# ---------- what the editor reads ----------

def test_the_editor_is_shown_the_standard_parts_and_the_whole_plan_with_ids():
    areas = plan(2, 1, needs={"t002": ["t001"]}, starter=True)
    assert plan_editor.headings_block({1: "Rims", 2: "Pads"}) == "<headings>\n1. Rims\n2. Pads\n</headings>"
    assert plan_editor.plan_block(areas) == (
        "<plan>\na1 | starter | Area 1\n"
        f"t001 | core | needs: - | Part b: {LINE}\nt002 | core | needs: t001 | Part c: {LINE}\n"
        f"a2 | subject | Area 2\nt003 | core | needs: - | Part d: {LINE}\n</plan>")


# ---------- an empty or broken answer ----------

@pytest.mark.parametrize("broken", [{}, {"covered": [], "repeats": [], "off_subject": [], "missing": [], "wrong_needs": []},
                                    {"covered": [{"n": 1, "topics": []}]},
                                    {"covered": [{"n": 1, "topics": []}], "repeats": [], "off_subject": [], "missing": [], "wrong_needs": None}])
def test_an_empty_or_broken_answer_is_not_taken_for_nothing_to_change(broken):
    with pytest.raises(ValidationError):
        Editor.model_validate(broken)


def test_an_answer_with_nothing_to_change_changes_nothing():
    areas = plan(5, 5, needs={"t002": ["t001"]})
    before = [a.model_dump() for a in areas]
    changes = apply(areas, edit())
    assert [a.model_dump() for a in areas] == before and changes.refused == [] and changes.covered == {1: []}


# ---------- unknown ids ----------

def test_unknown_ids_are_skipped_everywhere():
    areas = plan(10, 10)
    before = ids(areas)
    changes = apply(areas, edit(
        covered=[Covered(n=1, topics=["t999", "t001"])],
        repeats=[same("t001", "t999"), same("t999", "t002"), same("t003", "t003")],
        off_subject=[off("t999"), off("a1")],
        wrong_needs=[WrongNeed(topic="t999", need="t001"), WrongNeed(topic="t002", need="t999")],
        missing=[new("A lamp", area="a9")]))
    assert ids(areas) == before and changes.covered == {1: ["t001"]} and len(changes.refused) == 8


def test_an_unknown_place_or_need_of_a_new_topic_is_skipped_and_the_topic_still_added():
    areas = plan(3, 3)
    apply(areas, edit(missing=[new("A lamp", area="a1", after="t999", needs=["t999", "t005", "t001"])]))
    added = areas[0].topics[-1]
    assert added.name == "A lamp" and added.needs == ["t001"]          # the end of the area; a later topic cannot be needed


# ---------- too many removals ----------

def test_repeats_are_capped_and_the_most_alike_go_first():
    areas = plan(40)
    pairs = [(f"t{i:03d}", f"t{i + 20:03d}") for i in range(1, 19)]
    changes = apply(areas, edit(repeats=[same(k, d) for k, d in pairs]), *pairs)
    assert len(changes.repeats) == 14 and len(ids(areas)) == 26             # 35% of 40
    assert sum("over the limit of 14 repeats" in r for r in changes.refused) == 4


def test_a_repeat_that_is_not_alike_enough_or_joins_two_numbers_is_refused():
    areas = plan(10)
    areas[0].topics[2].name, areas[0].topics[3].name = "Speed 7 cassette", "Speed 9 cassette"
    by_id = vectors(areas, ("t003", "t004"))
    by_id["t002"] = [0.78 * a + (1 - 0.78 ** 2) ** 0.5 * b for a, b in zip(by_id["t001"], by_id["t002"])]
    changes = plan_editor.apply_editor(areas, edit(repeats=[same("t001", "t002"), same("t003", "t004")]), by_id, LIMITS, starter_limit=5)
    assert len(ids(areas)) == 10 and changes.repeats == []
    assert any("not alike enough" in r for r in changes.refused) and any("numbers in the names differ" in r for r in changes.refused)


def test_off_subject_topics_are_capped_in_the_editors_order():
    areas = plan(20, 20)
    changes = apply(areas, edit(off_subject=[off(f"t{i:03d}") for i in (9, 3, 7, 1, 5, 2)]))
    assert len(changes.off_subject) == 4                                      # 10% of 40
    assert [i for i in ids(areas) if i in ("t009", "t003", "t007", "t001", "t005", "t002")] == ["t002", "t005"]


def test_repeats_and_off_subject_together_stop_at_their_own_limit():
    areas = plan(40)
    pairs = [(f"t{i:03d}", f"t{i + 20:03d}") for i in range(1, 15)]
    changes = apply(areas, edit(repeats=[same(k, d) for k, d in pairs], off_subject=[off(f"t{i:03d}") for i in range(15, 20)]), *pairs)
    assert len(changes.repeats) + len(changes.off_subject) == 16 and len(ids(areas)) == 24          # 40% of 40
    assert any("over the limit of 16 removals" in r for r in changes.refused)


@pytest.mark.parametrize("size,kept", [(3, 3), (4, 3), (10, 4)])
def test_an_area_keeps_at_least_forty_percent_and_at_least_three_topics(size, kept):
    areas = plan(size, 40)
    drops = [f"t{i:03d}" for i in range(1, size + 1)]
    pairs = [(f"t{size + n:03d}", drop) for n, drop in enumerate(drops, start=1)]
    changes = apply(areas, edit(repeats=[same(k, d) for k, d in pairs]), *pairs)
    assert len(areas[0].topics) == kept
    assert len(changes.repeats) == size - kept


def test_a_starter_area_has_no_minimum_and_may_be_emptied():
    areas = plan(2, 30, starter=True)
    apply(areas, edit(off_subject=[off("t001"), off("t002")]))
    assert [a.id for a in areas] == ["a2"]


# ---------- a dropped topic that others need ----------

def test_needs_of_a_repeat_move_to_the_kept_topic():
    areas = plan(5, 5, needs={"t008": ["t004"]})
    changes = apply(areas, edit(repeats=[same("t002", "t004")]), ("t002", "t004"))
    assert areas[1].topics[2].needs == ["t002"] and changes.lost_links == []


def test_a_need_that_would_point_forward_is_dropped_and_reported():
    areas = plan(5, 5, needs={"t004": ["t002"]})
    changes = apply(areas, edit(repeats=[same("t008", "t002")]), ("t008", "t002"))
    assert areas[0].topics[2].needs == [] and changes.lost_links == ["'Part e' no longer needs 'Part c'"]


def test_needs_of_an_off_subject_topic_go_with_it():
    areas = plan(10, 10, needs={"t005": ["t004"]})
    changes = apply(areas, edit(off_subject=[off("t004")]))
    assert areas[0].topics[3].needs == [] and len(changes.lost_links) == 1


def test_a_starter_topic_that_a_later_topic_needs_is_not_off_subject():
    areas = plan(3, 30, needs={"t005": ["t002"]}, starter=True)
    changes = apply(areas, edit(off_subject=[off("t002"), off("t003")]))
    assert "t002" in ids(areas) and "t003" not in ids(areas) and any("needs this starter topic" in r for r in changes.refused)


def test_a_wrong_link_taken_out_first_no_longer_protects_the_starter_topic():
    areas = plan(3, 30, needs={"t005": ["t002"], "t006": ["t004"], "t007": ["t004"], "t008": ["t004"]}, starter=True)
    apply(areas, edit(off_subject=[off("t002")], wrong_needs=[WrongNeed(topic="t005", need="t002")]))
    assert "t002" not in ids(areas)


def test_a_topic_the_editor_lists_as_teaching_a_standard_part_is_not_off_subject():
    areas = plan(10, 10)
    changes = apply(areas, edit(covered=[Covered(n=1, topics=["t004", "t006"])], off_subject=[off("t004"), off("t002")],
                                repeats=[same("t002", "t006")]), ("t002", "t006"))
    assert "t004" in ids(areas) and "t002" in ids(areas)               # t002 now teaches what t006 taught
    assert changes.covered == {1: ["t004", "t002"]} and changes.off_subject == []


# ---------- a kept topic that is also dropped ----------

@pytest.mark.parametrize("repeats,left", [
    ([("t001", "t002"), ("t002", "t001")], ["t001", "t002", "t003"]),     # each keeps the other: both stay
    ([("t001", "t002"), ("t002", "t003")], ["t001", "t002"]),             # t002 is kept somewhere, so it stays
    ([("t001", "t002"), ("t001", "t003")], ["t001"]),                     # three of one lesson
    ([("t001", "t002"), ("t003", "t002")], ["t001", "t003"]),             # dropped only once
])
def test_an_id_that_is_kept_anywhere_is_never_dropped(repeats, left):
    areas = plan(10, 30)
    apply(areas, edit(repeats=[same(k, d) for k, d in repeats]), ("t001", "t002", "t003"))
    assert [t.id for t in areas[0].topics if t.id in ("t001", "t002", "t003")] == left


def test_the_kept_topic_takes_the_longest_new_line_and_no_line_from_a_refused_entry():
    areas = plan(10)
    apply(areas, edit(repeats=[same("t001", "t002", "Short new line here."), same("t001", "t003", "A much longer new line for this topic."),
                               same("t004", "t005", "This pair is not alike at all.")]), ("t001", "t002", "t003"))
    lines = {t.id: t.line for t in planner.topics_of(areas)}
    assert lines["t001"] == "A much longer new line for this topic." and lines["t004"] == LINE


# ---------- circles ----------

def test_no_answer_can_make_a_circle_in_the_prerequisites():
    areas = plan(5, 5, needs={"t002": ["t001"], "t007": ["t002"], "t009": ["t007"]})
    apply(areas, edit(repeats=[same("t009", "t001"), same("t007", "t002")],
                      missing=[new("A lamp", area="a1", needs=["t009", "t001"]), new("A bell", area="a2", after="t009", needs=["t009"])]),
          ("t009", "t001"), ("t007", "t002"))                              # apply() itself checks that every link points back


def test_wrong_links_only_removes_links_that_exist_and_at_most_a_quarter():
    needs = {f"t{i:03d}": ["t001"] for i in range(2, 10)}                  # 8 links
    areas = plan(10, needs=needs)
    changes = apply(areas, edit(wrong_needs=[WrongNeed(topic="t010", need="t001")]
                                + [WrongNeed(topic=t, need="t001") for t in needs]))
    assert len(changes.unlinked) == 2 and sum(t.needs == ["t001"] for t in planner.topics_of(areas)) == 6
    assert any("there is no such link" in r for r in changes.refused)


# ---------- missing topics ----------

def test_missing_topics_go_where_the_editor_says_in_the_editors_order():
    areas = plan(3, 3)
    apply(areas, edit(missing=[new("A lamp", after="t001"), new("A bell", after="t001", needs=["t001"]), new("A rack"),
                               new("Introduction to mudguards", area="a2", after="t006")]))
    assert [t.name for t in areas[0].topics] == ["A rack", "Part b", "A lamp", "A bell", "Part c", "Part d"]
    assert areas[1].topics[-1].name == "Mudguards" and areas[0].topics[3].needs == ["t001"]
    assert len(set(ids(areas))) == len(ids(areas)) and all(t.from_editor for t in planner.topics_of(areas) if t.name.startswith("A "))


def test_a_new_topic_behind_one_that_was_merged_away_follows_the_kept_one():
    areas = plan(5, 5)
    apply(areas, edit(repeats=[same("t001", "t003")], missing=[new("A lamp", after="t003", needs=["t003"])]), ("t001", "t003"))
    assert [t.name for t in areas[0].topics][:2] == ["Part b", "A lamp"] and areas[0].topics[1].needs == ["t001"]


def test_missing_topics_are_capped_and_repeated_or_empty_names_refused():
    areas = plan(3)
    changes = apply(areas, edit(missing=[new("Part b"), new("Introduction"), new("A lamp"), new("a lamp")]
                                + [new(f"Spare {named(i)}") for i in range(30)]))
    assert len(changes.added) == 20 and len(ids(areas)) == 23
    reasons = " ".join(changes.refused)
    assert "already has this name" in reasons and "says nothing" in reasons and "over the limit of 20" in reasons


def test_a_missing_topic_cannot_overfill_a_starter_area_and_is_foundation_there():
    areas = plan(4, 10, starter=True)
    changes = apply(areas, edit(missing=[new("A lamp", level="advanced"), new("A bell")]))
    assert len(areas[0].topics) == 5 and areas[0].topics[0].level == "foundation" and len(changes.refused) == 1


# ---------- standard parts ----------

def test_every_standard_part_is_listed_with_its_topics_or_as_missing():
    areas = plan(5, 5)
    changes = apply(areas, edit(covered=[Covered(n=1, topics=["t001"]), Covered(n=2, topics=[]), Covered(n=4, topics=["t999"]),
                                         Covered(n=5, topics=["t002"])], off_subject=[off("t003")],
                                missing=[new("A lamp", area="a2")]))
    report = plan_editor.coverage({n: f"Heading {n}" for n in range(1, 6)}, areas, changes.covered,
                                  {1: "Area 1", 2: "Area 2", 3: "Area 1", 4: "Area 2", 5: "Area 1"}, {"Area 2": ["A lamp"]}, {"t002"})
    assert [p["n"] for p in report["parts"]] == [1, 2, 3, 4, 5]
    assert [m["n"] for m in report["missing"]] == [2, 3, 4]          # empty, skipped by the editor, only an unknown id
    assert report["missing"][0]["added_in_area"] == ["A lamp"]
    assert report["only_left_out"] == [5]                            # taught only by a topic the hour limit cut
