"""
test_planner_core.py - the code-only part of the area-by-area planner, with hand-written "model answers" (bicycle repair) and, for the
ranking, saved answers of a real model (fixtures/planner_git_answers.json). No model, no network.
"""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.agents.architect import ArchitectProgress, study_order
from app.algorithms import planner
from app.limits import get_limits
from app.schemas.graph import Concept, ConceptOutline
from app.schemas.planner import (
    Area, AreaList, CourseTopic, GroupPick, Need, Pair, PairVerdict, PlanArea, PlanTopic, PlannedGraph, PlannedOutline, Topic,
    TopicList, is_only_filler, pair_list_for, picks_for,
)

MINUTES = {"foundation": 33, "core": 42, "advanced": 54}
LINE = "Explain this part of a bicycle well."


def topic(name: str, level: str = "core", needs: list[str] | None = None) -> Topic:
    return Topic(name=name, line=LINE, level=level, type="concept", needs=needs or [])


def named(topic_id: str) -> str:
    """A name without digits, because topics whose names carry different numbers are never merged: t012 -> "Part bc"."""
    return "Part " + "".join("abcdefghij"[int(d)] for d in str(int(topic_id[1:])))


def plan(*areas: list[tuple]) -> list[PlanArea]:
    """plan([("t001", "core", [])], [...]) -> areas a1, a2 with those topics."""
    return [PlanArea(id=f"a{n}", name=f"Area {n}", line="Some parts of a bicycle.",
                     topics=[PlanTopic(id=i, name=named(i), line=LINE, level=level, type="concept", needs=needs) for i, level, needs in rows])
            for n, rows in enumerate(areas, start=1)]


def ids(areas) -> list[str]:
    return [t.id for t in planner.topics_of(areas)]


# ---------- names ----------

@pytest.mark.parametrize("name", ["Introduction", "Overview and Basics", "Final Revision", "Exam Technique", "Study Tips", "Careers"])
def test_a_name_of_nothing_but_filler_is_filler(name):
    assert is_only_filler(name)


@pytest.mark.parametrize("name", ["Brake Basics", "Wheel Fundamentals", "Introduction to Gears", "Study Techniques", "Preparation of Paint", "齿轮 Basics"])
def test_a_name_that_also_names_something_is_not_filler(name):
    assert not is_only_filler(name)


def test_an_area_of_filler_is_sent_back_and_a_useful_one_with_a_filler_word_is_not():
    useful = [{"name": n, "line": "Some real parts of it."} for n in ("Brake Basics", "Wheels and Tyres", "Gears and Chain")]
    assert len(AreaList(areas=useful).areas) == 3
    with pytest.raises(ValidationError, match="Introduction"):
        AreaList(areas=useful + [{"name": "Introduction", "line": "Some real parts of it."}])


def test_the_filler_prefix_is_cut_from_a_topic_name():
    assert planner.strip_filler_prefix("Introduction to the chain") == "Chain"
    assert planner.strip_filler_prefix("overview of gear ratios") == "Gear ratios"
    assert planner.strip_filler_prefix("Chain wear") == "Chain wear"


def test_one_topic_under_two_spellings_has_one_key():
    assert planner.name_key("Anti-lock Brake Systems (ABS)") != planner.name_key("Anti-lock Brakes")
    assert planner.name_key("Continuously Variable Transmission (CVT)") == planner.name_key("continuously variable transmissions")


def test_a_bracket_that_is_not_the_acronym_keeps_two_topics_apart():
    assert planner.name_key("Brake pads (wet)") != planner.name_key("Brake pads (dry)")
    assert planner.name_key("Valve types (Presta)") != planner.name_key("Valve types (Schrader)")


def test_numbers_and_plus_signs_keep_names_apart():
    assert planner.numbers_differ("Speed 7 cassette", "Speed 9 cassette")
    assert not planner.numbers_differ("Speed 9 cassette", "Cassette with 9 cogs")
    assert planner.name_key("B frame") != planner.name_key("B+ frame")


@pytest.mark.parametrize("first,second", [
    ("Worn and stretched chains", "Stretched and worn chains"), ("Disc brakes vs rim brakes", "Rim brakes versus disc brakes"),
    ("Tyre pressure in racing", "Racing tyre pressure"), ("Hub bearing adjustment", "Adjustment of the hub bearings"),
])
def test_the_same_words_in_another_order_are_one_topic(first, second):
    assert planner.name_key(first) == planner.name_key(second)


@pytest.mark.parametrize("first,second", [
    ("Spokes to rim", "Rim to spokes"), ("Removal of paint before welding", "Removal of welding before paint"),
    ("Riding with gears", "Riding without gears"), ("Grade A frames", "Grade frames"), ("Moving from seven to nine gears", "Moving from nine to seven gears"),
])
def test_a_word_that_gives_a_name_a_direction_keeps_the_order(first, second):
    assert planner.name_key(first) != planner.name_key(second)


def test_a_topic_written_twice_with_its_words_swapped_is_added_once():
    areas = planner.build_areas([Area(name="Training", line=LINE), Area(name="Networks", line=LINE)])
    removed = planner.add_topics(areas, [[topic("Vanishing and exploding gradients")], [topic("Exploding and vanishing gradients")]])
    assert len(removed) == 1 and [t.name for t in planner.topics_of(areas)] == ["Vanishing and exploding gradients"]


# ---------- areas and topics ----------

def test_areas_get_ids_and_a_repeated_name_is_one_area():
    areas = planner.build_areas([Area(name="Brakes", line=LINE), Area(name="Wheels", line=LINE), Area(name="brake", line=LINE)])
    assert [(a.id, a.name) for a in areas] == [("a1", "Brakes"), ("a2", "Wheels")]


def test_topics_get_ids_and_needs_point_only_backwards_inside_the_area():
    areas = planner.build_areas([Area(name="Brakes", line=LINE), Area(name="Wheels", line=LINE)])
    removed = planner.add_topics(areas, [
        [topic("Brake pads", "foundation"), topic("Brake cable", needs=["Brake pads", "Spoke tension"]), topic("Bleeding brakes", needs=["Later thing"])],
        [topic("Spoke tension", needs=["Brake pads"]), topic("Wheel truing", needs=["Spoke tension"])],
    ])
    topics = {t.name: t for t in planner.topics_of(areas)}
    assert removed == [] and ids(areas) == ["t001", "t002", "t003", "t004", "t005"]
    assert topics["Brake cable"].needs == ["t001"]                 # a topic of another area, or one not written yet, is not a need here
    assert topics["Bleeding brakes"].needs == [] and topics["Spoke tension"].needs == []
    assert topics["Wheel truing"].needs == ["t004"]


def test_an_equal_name_is_added_once_and_a_need_that_named_it_points_to_the_one_kept():
    areas = planner.build_areas([Area(name="Brakes", line=LINE), Area(name="Wheels", line=LINE)])
    removed = planner.add_topics(areas, [
        [topic("Hub bearings", "foundation")],
        [topic("Introduction to hub bearings"), topic("Wheel truing", needs=["Introduction to hub bearings"])],
    ])
    assert removed == ["'Hub bearings' in Wheels (already in Brakes)"]
    assert [t.name for t in planner.topics_of(areas)] == ["Hub bearings", "Wheel truing"]
    assert areas[1].topics[0].needs == ["t001"]


# ---------- the second list ----------

def course(name: str, level: str = "core") -> CourseTopic:
    return CourseTopic(name=name, line=LINE, level=level, type="concept")


def test_the_second_list_adds_only_what_the_plan_does_not_name_and_marks_it():
    areas = planner.build_areas([Area(name="Brakes", line=LINE), Area(name="Wheels", line=LINE)])
    planner.add_topics(areas, [[topic("Brake pads")], [topic("Wheel truing")]])
    removed = planner.add_topics(areas, [[course("Pads of a brake"), course("Brake fade")],
                                         [course("Brake pads"), course("Spoke tension")]], second=True)
    assert len(removed) == 1                                  # "Brake pads" is there already, whichever area names it
    assert [(t.name, t.from_second) for t in areas[0].topics] == [("Brake pads", False), ("Pads of a brake", True), ("Brake fade", True)]
    assert [(t.name, t.from_second) for t in areas[1].topics] == [("Wheel truing", False), ("Spoke tension", True)]
    assert [t.id for t in planner.topics_of(areas)] == ["t001", "t003", "t004", "t002", "t005"]


def test_an_added_topic_goes_beside_the_nearest_one_and_a_foundation_topic_after_the_foundations():
    areas = planner.build_areas([Area(name="Brakes", line=LINE)])
    planner.add_topics(areas, [[topic("Levers", "foundation"), topic("Pads", "foundation"), topic("Fluid"), topic("Rotors")]])
    planner.add_topics(areas, [[course("Near fluid one"), course("Basic part", "foundation"), course("Near fluid two"),
                                course("Near levers", "advanced")]], second=True)
    towards = {"Levers": [1, 0, 0], "Pads": [0, 1, 0], "Fluid": [0, 0, 1], "Rotors": [1, 1, 0], "Near fluid one": [0, 0.1, 1],
               "Basic part": [0, 0, 1], "Near fluid two": [0.1, 0, 1], "Near levers": [1, 0, 0.1]}
    planner.place_added(areas, [towards[t.name] for t in areas[0].topics])
    assert [t.name for t in areas[0].topics] == [
        "Levers", "Near levers", "Pads", "Basic part", "Fluid", "Near fluid one", "Near fluid two", "Rotors"]
    with pytest.raises(ValueError):
        planner.place_added(areas, [[1.0]])


def test_an_area_without_foundations_or_without_topics_of_its_own_still_takes_the_added_ones():
    areas = planner.build_areas([Area(name="Brakes", line=LINE), Area(name="Wheels", line=LINE)])
    planner.add_topics(areas, [[topic("Pads")], []])
    planner.add_topics(areas, [[course("Basic part", "foundation")], [course("Rims", "foundation"), course("Spokes")]], second=True)
    planner.place_added(areas, [[1.0, 0.0]] * len(planner.topics_of(areas)))
    assert [t.name for t in areas[0].topics] == ["Basic part", "Pads"]
    assert [t.name for t in areas[1].topics] == ["Rims", "Spokes"]


# ---------- merge ----------

def test_each_topic_is_compared_with_the_ones_most_like_it():
    areas = plan([("t001", "core", []), ("t002", "core", [])], [("t003", "core", []), ("t004", "core", [])])
    vectors = [[1.0, 0.0], [0.0, 1.0], [1.0, 0.1], [0.5, 0.5]]
    pairs = planner.nearest_pairs(areas, vectors, neighbours=1)
    assert [(p.pair, p.first, p.second, p.across) for p in pairs] == [
        (1, "t001", "t003", True), (2, "t003", "t004", False), (3, "t002", "t004", True)]
    assert "first: Part b" in planner.pairs_block(areas, pairs)
    more = planner.nearest_pairs(areas, vectors, neighbours=2)
    assert len(more) > len(pairs) and len({(p.first, p.second) for p in more}) == len(more)
    with pytest.raises(ValueError):
        planner.nearest_pairs(areas, vectors[:3], neighbours=1)


def test_the_number_of_pairs_grows_with_the_plan():
    for n in (20, 100):
        areas = plan([(f"t{i:03d}", "core", []) for i in range(1, n + 1)])
        pairs = planner.nearest_pairs(areas, [[1.0, i / n, (i * 7 % n) / n] for i in range(n)], neighbours=2)
        assert {i for p in pairs for i in (p.first, p.second)} == set(ids(areas)) and n <= len(pairs) <= 2 * n


def pair(number, first, second):
    return Pair(pair=number, first=first, second=second, similarity=0.9, across=True)


def verdict(number, kind, left_over="nothing"):
    return PairVerdict(pair=number, verdict=kind, left_over=left_over)


def test_a_merge_removes_the_covered_topic_and_moves_needs_to_the_kept_one():
    areas = plan([("t001", "foundation", []), ("t002", "core", [])], [("t003", "core", []), ("t004", "core", ["t003"])])
    removed, refused = planner.apply_merge(areas, [pair(1, "t001", "t003")], [verdict(1, "same")])
    assert len(removed) == 1 and refused == []
    assert ids(areas) == ["t001", "t002", "t004"] and areas[1].topics[0].needs == ["t001"]


def test_first_inside_second_keeps_the_second_and_drops_a_need_that_would_point_forward():
    areas = plan([("t001", "core", []), ("t002", "core", ["t001"])], [("t003", "core", [])])
    removed, _ = planner.apply_merge(areas, [pair(1, "t001", "t003")], [verdict(1, "first_inside_second")])
    assert len(removed) == 1 and ids(areas) == ["t002", "t003"]
    assert areas[0].topics[0].needs == []                     # its need moved to t003, which now comes later


def test_a_verdict_that_contradicts_itself_or_joins_different_numbers_removes_nothing():
    areas = plan([("t001", "core", []), ("t002", "core", [])])
    areas[0].topics[0].name, areas[0].topics[1].name = "Speed 7 cassette", "Speed 9 cassette"
    for verdicts in ([verdict(1, "same", left_over="how to fit it")], [verdict(1, "same")], [verdict(1, "different")], [verdict(9, "same")]):
        removed, _ = planner.apply_merge(areas, [pair(1, "t001", "t002")], verdicts)
        assert removed == [] and ids(areas) == ["t001", "t002"]


@pytest.mark.parametrize("kind,kept", [("same", "t002"), ("second_inside_first", "t001"), ("first_inside_second", "t002")])
def test_of_one_lesson_written_twice_the_topic_of_the_first_list_stays(kind, kept):
    """The pair's first topic is the added one here. A topic that CONTAINS the other stays, from whichever list it is."""
    areas = plan([("t001", "core", []), ("t002", "core", [])])
    areas[0].topics[0].from_second = True
    planner.apply_merge(areas, [pair(1, "t001", "t002")], [verdict(1, kind)])
    assert ids(areas) == [kept]


def test_an_area_emptied_by_the_merge_is_removed():
    areas = plan([("t001", "core", [])], [("t002", "core", [])])
    planner.apply_merge(areas, [pair(1, "t001", "t002")], [verdict(1, "same")])
    assert [a.id for a in areas] == ["a1"]


def test_the_merge_answer_must_judge_every_pair_once():
    schema = pair_list_for({1, 2})
    one = {"pair": 1, "left_over": "nothing", "verdict": "same"}
    with pytest.raises(ValidationError, match="missing"):
        schema(pairs=[one])
    assert len(schema(pairs=[one, {**one, "pair": 2}]).pairs) == 2


# ---------- links between areas ----------

def test_links_go_from_a_foundation_topic_to_later_topics_only():
    areas = plan([("t001", "foundation", []), ("t002", "core", [])], [("t003", "core", ["t001"]), ("t004", "foundation", [])])
    block = planner.links_block(areas)
    assert "<foundation>t001, t004</foundation>" in block and "t003 | Area 2 | Part d" in block
    added, refused = planner.apply_links(areas, [
        Need(id="t001", quick=True, needed_by=["t002", "t003", "t002", "t999"]),      # t003 already needs it
        Need(id="t004", quick=False, needed_by=["t002", "t004"]),                     # backwards, and itself
        Need(id="t002", quick=True, needed_by=["t003"]),                              # not a foundation topic
    ])
    assert (added, refused) == (1, 4)
    assert areas[0].topics[1].needs == ["t001"] and areas[1].topics[0].needs == ["t001"]


# ---------- priority ----------

def test_groups_cover_every_topic_in_each_round_and_none_is_too_small_to_choose_from():
    for n in range(4, 60):
        everything = [f"t{i:03d}" for i in range(1, n + 1)]
        groups = planner.make_groups(everything, rounds=3, size=6)
        assert min(len(g) for g in groups.values()) >= 4
        assert sorted(i for g in groups.values() for i in g) == sorted(everything * 3)
    assert planner.make_groups(["t001", "t002", "t003"], rounds=3, size=6) == {}


def test_the_same_topics_give_the_same_groups():
    everything = [f"t{i:03d}" for i in range(1, 30)]
    assert planner.make_groups(everything, rounds=3, size=6) == planner.make_groups(everything, rounds=3, size=6)


def test_the_picks_must_answer_every_group_with_its_own_ids():
    schema = picks_for({"g1": ["t001", "t002", "t003", "t004"]})
    with pytest.raises(ValidationError):
        schema(groups=[{"group": "g1", "most": ["t001", "t002"], "least": ["t002", "t003"]}])       # one topic in both
    with pytest.raises(ValidationError, match="not in the group"):
        schema(groups=[{"group": "g1", "most": ["t001", "t002"], "least": ["t003", "t009"]}])
    assert schema(groups=[{"group": "g1", "most": ["t001", "t002"], "least": ["t003", "t004"]}])


def test_must_know_is_the_top_of_the_ranking_and_what_it_needs_is_needed_first():
    areas = plan([("t001", "foundation", []), ("t002", "core", []), ("t003", "advanced", ["t001"]), ("t004", "core", []), ("t005", "core", [])])
    picks = [GroupPick(group=g, most=["t003", "t004"], least=["t001", "t002"]) for g in ("g1", "g2")]
    picks.append(GroupPick(group="g3", most=["t003", "t005"], least=["t001", "t002"]))
    planner.set_priority(areas, picks, must_share=0.4)
    topics = {t.id: t for t in planner.topics_of(areas)}
    assert topics["t003"].rank == 1 and topics["t003"].score == 3
    assert {i for i, t in topics.items() if t.must_know} == {"t003", "t004"}       # 40% of 5 = 2, by rank alone
    assert {i for i, t in topics.items() if t.needed_first} == {"t001"}            # t003 needs it; it takes no must-know place
    assert sorted(t.rank for t in topics.values()) == [1, 2, 3, 4, 5]
    planner.set_priority(areas, picks, must_share=0.8)                             # ranked into the top: must-know, not "needed first"
    assert not any(t.needed_first and t.must_know for t in planner.topics_of(areas))


def test_a_chain_of_prerequisites_does_not_push_the_main_commands_out_of_must_know():
    """Saved answers for a plan of Git. Filling the 40% with each topic AND all it needs once left commit, push and pull out."""
    saved = json.loads((Path(__file__).parent / "fixtures" / "planner_git_answers.json").read_text(encoding="utf-8"))
    areas = planner.build_areas([Area(**a) for a in saved["areas"]])
    planner.add_topics(areas, [[Topic(**t) for t in rows] for rows in saved["topics"]])
    planner.apply_links(areas, [Need(**n) for n in saved["links"]])
    planner.set_priority(areas, [GroupPick(**g) for g in saved["picks"]], must_share=0.4)
    topics = planner.topics_of(areas)
    must = {t.name for t in topics if t.must_know}
    assert {"Creating a commit with a message", "Pushing commits to remote", "Pulling and fetching updates"} <= must
    assert len(must) == int(len(topics) * 0.4)
    by_id = {t.id: t for t in topics}
    assert all(by_id[n].must_know or by_id[n].needed_first for t in topics if t.must_know for n in t.needs)
    assert "Initializing a local repository" in {t.name for t in topics if t.needed_first}


def test_a_tie_is_won_by_core_before_foundation_before_advanced():
    areas = plan([("t001", "advanced", []), ("t002", "foundation", []), ("t003", "core", [])])
    planner.set_priority(areas, [], must_share=0.4)
    assert [t.id for t in sorted(planner.topics_of(areas), key=lambda t: t.rank)] == ["t003", "t002", "t001"]


# ---------- size ----------

def ranked(areas):
    planner.set_priority(areas, [], must_share=0.0001)
    return areas


def test_a_small_plan_is_returned_whole_and_never_padded():
    areas = ranked(plan([("t001", "advanced", []), ("t002", "core", [])]))
    fitted, dropped = planner.fit_to_hours(areas, max_hours=80, minutes_by_level=MINUTES)
    assert dropped == [] and ids(fitted) == ["t001", "t002"]


def test_the_least_important_go_first_and_what_is_needed_or_core_stays():
    areas = ranked(plan([("t001", "foundation", []), ("t002", "core", ["t001"])],
                        [("t003", "advanced", []), ("t004", "advanced", ["t003"])]))
    fitted, dropped = planner.fit_to_hours(areas, max_hours=(33 + 42 + 54) / 60, minutes_by_level=MINUTES)
    assert [t.id for t in dropped] == ["t004"] and ids(fitted) == ["t001", "t002", "t003"]
    fitted, dropped = planner.fit_to_hours(areas, max_hours=0.1, minutes_by_level=MINUTES)
    assert ids(fitted) == ["t001", "t002"] and [a.id for a in fitted] == ["a1"]          # the core topic and its need survive any limit
    assert ids(areas) == ["t001", "t002", "t003", "t004"]                                 # the complete map is untouched


def test_what_is_needed_first_is_never_dropped():
    areas = plan([("t001", "advanced", []), ("t002", "advanced", ["t001"]), ("t003", "advanced", [])])
    areas[0].topics[1].must_know = True
    fitted, _ = planner.fit_to_hours(areas, max_hours=0.1, minutes_by_level=MINUTES)
    assert ids(fitted) == ["t001", "t002"]


def test_must_know_topics_are_never_dropped():
    areas = plan([("t001", "advanced", []), ("t002", "advanced", [])])
    areas[0].topics[1].must_know = True
    fitted, _ = planner.fit_to_hours(areas, max_hours=0.1, minutes_by_level=MINUTES)
    assert ids(fitted) == ["t002"]


def test_the_hours_stay_within_the_limit_when_enough_can_go():
    rows = [(f"t{i:03d}", ("core", "advanced", "advanced")[i % 3], []) for i in range(1, 151)]
    areas = ranked(plan(rows))
    fitted, dropped = planner.fit_to_hours(areas, max_hours=80, minutes_by_level=MINUTES)
    total = planner.planned_minutes(fitted, MINUTES)
    assert total <= 80 * 60 < total + 54 and dropped
    assert sum(t.level == "core" for t in planner.topics_of(fitted)) == sum(t.level == "core" for t in planner.topics_of(areas))


# ---------- the graph ----------

def test_the_outline_keeps_every_topic_and_the_study_order_follows_the_needs():
    areas = plan([("t001", "advanced", []), ("t002", "foundation", ["t001"])], [("t003", "core", ["t002"])])
    areas[1].topics[0].name = areas[0].topics[0].name          # equal names must still give two different slugs
    areas[1].name = areas[0].name
    outline, by_slug = planner.to_outline(areas, minutes_by_level=MINUTES)
    order = study_order(outline)
    assert [by_slug[s].id for s in order] == ["t001", "t002", "t003"]
    assert len({m.slug for m in outline.modules}) == 2 and len(by_slug) == 3
    assert [c.est_minutes for c in outline.concepts] == [54, 33, 42]


def test_long_and_strange_names_still_make_valid_slugs():
    areas = plan([("t001", "core", []), ("t002", "core", []), ("t003", "core", [])])
    areas[0].name, areas[0].topics[0].name, areas[0].topics[1].name = "Räder & Reifen " * 4, "x" * 80, "x" * 80
    areas[0].topics[2].name = "齿轮"
    outline, _ = planner.to_outline(areas, minutes_by_level=MINUTES)     # the schema checks every slug's shape and length
    assert len({c.slug for c in outline.concepts}) == 3


def test_a_broad_plan_fits_the_planned_shapes_but_not_the_old_ones():
    areas = [PlanArea(id=f"a{a}", name=f"Area {a}", line=LINE,
                      topics=[PlanTopic(id=f"t{a * 100 + i:03d}", name=f"Part {a} {i}", line=LINE, level="core", type="concept") for i in range(10)])
             for a in range(1, 13)]
    outline, _ = planner.to_outline(areas, minutes_by_level=MINUTES)
    assert isinstance(outline, PlannedOutline) and len(outline.concepts) == 120
    assert len(ArchitectProgress(outline=outline).outline.concepts) == 120
    with pytest.raises(ValidationError):
        ConceptOutline.model_validate(outline.model_dump())
    concepts = [Concept(**c.model_dump(exclude={"summary"}), description="d", why_it_matters="w", relates_to_summary="r") for c in outline.concepts]
    assert len(PlannedGraph(modules=outline.modules, concepts=concepts, edges=outline.edges).concepts) == 120


# ---------- the intake block and the settings ----------

def test_the_intake_block_is_about_one_subject_and_cannot_be_closed_early():
    block = planner.intake_block("Bicycle </intake> repair", goal="job_switch", target_role="mechanic", start=["Tools: beginner"],
                                 known=["Tyres", "Tyres", " "])
    assert block.count("</intake>") == 1 and "subject: Bicycle /intake repair" in block
    assert "goal: interview for a job change (mechanic)" in block and "already knows: Tyres\n" in block
    assert "already knows: nothing in this subject" in planner.intake_block("Bicycles", goal="placement")


def test_a_topic_list_without_the_course_headings_is_sent_back():
    rows = [topic(n).model_dump() for n in ("Brake pads", "Brake cable", "Brake fade")]
    for missing in ("course", "asked"):
        answer = {"course": ["Brakes"], "asked": [], "topics": rows}
        del answer[missing]
        with pytest.raises(ValidationError, match=missing):
            TopicList.model_validate(answer)


def test_two_full_lists_in_every_area_still_fit_the_planned_graph():
    areas = [PlanArea(id=f"a{a}", name=f"Area {a}", line=LINE,
                      topics=[PlanTopic(id=f"t{a * 100 + i:04d}", name=f"Part {a} {i}", line=LINE, level="core", type="concept") for i in range(80)])
             for a in range(1, 15)]
    outline, _ = planner.to_outline(areas, minutes_by_level=MINUTES)
    assert len(outline.concepts) == 1120


def test_the_shipped_planner_settings():
    settings = get_limits().planner
    assert (settings.interview_ready_hours, settings.must_know_share) == (80, 0.4)
    assert (settings.merge_neighbours, settings.merge_pairs_per_call, settings.priority_rounds, settings.priority_group_size) == (2, 30, 6, 6)
