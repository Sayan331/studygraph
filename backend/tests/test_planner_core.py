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
    Area, AreaList, CourseHeading, CourseTopic, GroupPick, Need, PlanArea, PlanTopic, PlannedGraph, PlannedOutline, StarterTopicList,
    Topic, TopicList, is_only_filler, picks_for,
)
from app.schemas.profile import DomainLevel, Intake, ProfilerAnswer

MINUTES = {"foundation": 33, "core": 42, "advanced": 54}
LINE = "Explain this part of a bicycle well."


def topic(name: str, level: str = "core", needs: list[str] | None = None) -> Topic:
    return Topic(name=name, line=LINE, level=level, type="concept", needs=needs or [])


def named(topic_id: str) -> str:
    """A name without digits, because topics whose names carry different numbers are never merged: t012 -> "Part bc"."""
    return "Part " + "".join("abcdefghij"[int(d)] for d in str(int(topic_id[1:])))


def area_of(name: str, kind: str = "subject", covers: list[int] | None = None) -> Area:
    return Area(name=name, line=LINE, kind=kind, covers=covers or [])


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
    def area(name, kind="subject"):
        return {"name": name, "line": "Some real parts of it.", "kind": kind, "covers": []}

    def answer(areas):
        return AreaList(usual_background="They can ride.", course=[{"n": n, "heading": f"Part {n}"} for n in (1, 2, 3)], areas=areas)

    useful = [area(n) for n in ("Brake Basics", "Wheels and Tyres", "Gears and Chain")]
    assert len(answer(useful).areas) == 3
    with pytest.raises(ValidationError, match="Introduction"):
        answer(useful + [area("Introduction")])
    with pytest.raises(ValidationError, match="subject"):
        answer([area(n, "starter") for n in ("Spanners", "Levers", "Stands")])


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
    ("Layer 4 load balancing", "Layer 7 load balancing"), ("IPv4 addressing", "IPv6 addressing"), ("L1 regularisation", "L2 regularisation"),
    ("TLS 1.2 handshake", "TLS 1.3 handshake"), ("HTTP/2 multiplexing", "HTTP/3 multiplexing"), ("32-bit integers", "64-bit integers"),
    ("7 speed chain", "Speed 9 chain"), ("L1 and L2 caches", "L1 caches"),
])
def test_one_word_with_two_numbers_means_two_topics(first, second):
    assert planner.numbers_differ(first, second)


@pytest.mark.parametrize("first,second", [
    ("IPv4 address and subnet basics", "Subnet masks and network prefixes"), ("HTTP/2 multiplexing", "HTTP 2 multiplexing"),
    ("The 3 way handshake", "Opening a connection"), ("IPv4 subnetting", "IPv4 subnet masks"), ("Top 10 risks", "Common risks"),
])
def test_a_number_that_the_other_name_says_nothing_about_keeps_nothing_apart(first, second):
    assert not planner.numbers_differ(first, second)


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
    areas = planner.build_areas([area_of("Training"), area_of("Networks")])
    removed = planner.add_topics(areas, [[topic("Vanishing and exploding gradients")], [topic("Exploding and vanishing gradients")]])
    assert len(removed) == 1 and [t.name for t in planner.topics_of(areas)] == ["Vanishing and exploding gradients"]


# ---------- areas and topics ----------

def test_areas_get_ids_and_a_repeated_name_is_one_area():
    areas = planner.build_areas([area_of("Brakes"), area_of("Wheels"), area_of("brake")])
    assert [(a.id, a.name) for a in areas] == [("a1", "Brakes"), ("a2", "Wheels")]


def test_topics_get_ids_and_needs_point_only_backwards_inside_the_area():
    areas = planner.build_areas([area_of("Brakes"), area_of("Wheels")])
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
    areas = planner.build_areas([area_of("Brakes"), area_of("Wheels")])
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
    areas = planner.build_areas([area_of("Brakes"), area_of("Wheels")])
    planner.add_topics(areas, [[topic("Brake pads")], [topic("Wheel truing")]])
    removed = planner.add_topics(areas, [[course("Pads of a brake"), course("Brake fade")],
                                         [course("Brake pads"), course("Spoke tension")]], second=True)
    assert len(removed) == 1                                  # "Brake pads" is there already, whichever area names it
    assert [(t.name, t.from_second) for t in areas[0].topics] == [("Brake pads", False), ("Pads of a brake", True), ("Brake fade", True)]
    assert [(t.name, t.from_second) for t in areas[1].topics] == [("Wheel truing", False), ("Spoke tension", True)]
    assert [t.id for t in planner.topics_of(areas)] == ["t001", "t003", "t004", "t002", "t005"]


def test_an_added_topic_goes_beside_the_nearest_one_and_a_foundation_topic_after_the_foundations():
    areas = planner.build_areas([area_of("Brakes")])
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
    areas = planner.build_areas([area_of("Brakes"), area_of("Wheels")])
    planner.add_topics(areas, [[topic("Pads")], []])
    planner.add_topics(areas, [[course("Basic part", "foundation")], [course("Rims", "foundation"), course("Spokes")]], second=True)
    planner.place_added(areas, [[1.0, 0.0]] * len(planner.topics_of(areas)))
    assert [t.name for t in areas[0].topics] == ["Basic part", "Pads"]
    assert [t.name for t in areas[1].topics] == ["Rims", "Spokes"]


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
    areas = planner.build_areas([Area(kind="subject", covers=[], **a) for a in saved["areas"]])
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
    blank = planner.intake_block("Bicycles", goal="placement")
    assert "already knows: nothing in this subject" in blank
    assert "start: the usual background for this subject (the form says nothing about it)\n" in blank


# ---------- where the learner starts ----------

def level(domain: str, lvl: str, reason: str = "Says so.") -> DomainLevel:
    return DomainLevel(domain=domain, level=lvl, reason=reason)


BLANK = Intake(topics=["Bicycles"])
TOLD = Intake(topics=["Bicycles"], background="I have changed a tyre.")


@pytest.mark.parametrize("reason", ["Not mentioned in the form.", "not mentioned in the form", "Not mentioned in the form. Assumed."])
def test_a_level_the_learner_said_nothing_about_never_reaches_the_planner(reason):
    assert planner.learner_start([level("Physics", "none", reason)], TOLD) == ([], False)


def test_only_their_own_words_make_a_beginner_and_only_about_what_comes_before():
    start, beginner = planner.learner_start([level("Bicycles", "none"), level("Hand tools", "intermediate")], TOLD)
    assert start == ["Bicycles: none", "Hand tools: intermediate"] and not beginner        # "none" in the subject itself is not before it
    for lvl in ("none", "beginner"):
        assert planner.learner_start([level("Hand tools", lvl)], TOLD)[1]


def test_a_blank_form_gives_no_level_however_the_model_words_its_reason():
    assumed = [level("Hand tools", "beginner", "Assumed you have the usual background, because the form does not mention it.")]
    form = Intake(topics=["Bicycles"], target_role="mechanic", deadline_days=30, preferred_channels=["@spokes"], known_topics=["  "],
                  answers=[ProfilerAnswer(question="Have you used a spanner?", answer=" ")])
    assert planner.learner_start(assumed, BLANK) == ([], False)
    assert planner.learner_start(assumed, form) == ([], False)


@pytest.mark.parametrize("said", [{"background": "I have changed a tyre."}, {"known_topics": ["Tyres"]},
                                  {"answers": [ProfilerAnswer(question="Have you used a spanner?", answer="Never.")]}])
def test_anything_the_learner_wrote_about_themselves_is_not_a_blank_form(said):
    assert planner.learner_start([level("Hand tools", "none")], Intake(topics=["Bicycles"], **said)) == (["Hand tools: none"], True)


@pytest.mark.parametrize("domain,subject,itself", [
    ("Computer Networking", "Computer Networks", True), ("Git basics", "Git", True), ("Gear shifting", "Gear shifting", True),
    ("Retrieval-Augmented Generation (RAG)", "RAG", True), ("Mathematics for bicycle repair", "Bicycle repair", False),
    ("Command line", "Git", False), ("Networks", "Computer Networks", False),
])
def test_a_level_about_the_subject_itself_is_told_apart_from_a_prerequisite(domain, subject, itself):
    assert planner.is_subject_itself(domain, [subject]) is itself


# ---------- areas, standard parts and starter areas ----------

def headings(*texts: str) -> list[CourseHeading]:
    return [CourseHeading(n=n, heading=t) for n, t in enumerate(texts, start=1)]


def test_a_number_used_twice_keeps_both_parts():
    found = planner.numbered_headings([CourseHeading(n=1, heading="Rims"), CourseHeading(n=1, heading="Hubs"),
                                       CourseHeading(n=2, heading="Pads")])
    assert found == {1: "Rims", 3: "Hubs", 2: "Pads"}


def test_starter_areas_come_first_only_so_many_and_cover_nothing_and_cases_come_last():
    areas = planner.build_areas([area_of("Faults", "cases", [3]), area_of("Brakes", covers=[1]), area_of("Spanners", "starter", [2]),
                                 area_of("Stands", "starter"), area_of("Wheels", covers=[2])], max_starters=1)
    assert [(a.id, a.name, a.kind, a.covers) for a in areas] == [
        ("a1", "Spanners", "starter", []), ("a2", "Brakes", "subject", [1]), ("a3", "Wheels", "subject", [2]), ("a4", "Faults", "cases", [3])]
    assert [a.name for a in planner.build_areas([area_of("Spanners", "starter"), area_of("Brakes")], max_starters=0)] == ["Brakes"]


def test_a_name_given_to_a_starter_area_and_a_subject_area_is_a_subject_area():
    areas = planner.build_areas([area_of("Brakes", "starter"), area_of("Brakes", covers=[1])])
    assert [(a.name, a.kind, a.covers) for a in areas] == [("Brakes", "subject", [1])]


def test_every_standard_part_gets_exactly_one_area():
    """In two areas: the first keeps it. In none: the closest subject area. Unknown numbers are forgotten."""
    parts = planner.numbered_headings(headings("Rims", "Pads", "Lamps", "Bells"))
    areas = planner.build_areas([area_of("Wheels", covers=[1, 2, 9, 1]), area_of("Brakes", covers=[2]), area_of("Faults", "cases")])
    homeless = planner.claim_headings(areas, parts)
    assert homeless == [3, 4] and [a.covers for a in areas] == [[1, 2], [], []]
    planner.house_headings(areas, homeless, [[1.0, 0.0], [0.0, 1.0]], [[0.1, 1.0], [1.0, 0.1]])
    assert [a.covers for a in areas] == [[1, 2, 4], [3], []]                    # never the cases area
    assert sorted(n for a in areas for n in a.covers) == list(parts)
    with pytest.raises(ValueError):
        planner.house_headings(areas, homeless, [[1.0]], [[1.0]])


def test_a_starter_area_is_cut_to_its_limit_and_is_all_foundation():
    cut = planner.starter_topics([topic(f"Tool {c}", "core") for c in "abcdefg"], 5)
    assert [t.name for t in cut] == [f"Tool {c}" for c in "abcde"] and {t.level for t in cut} == {"foundation"}


def test_a_starter_area_may_answer_with_one_topic_and_no_interview_list():
    one = {"course": ["Spanners"], "topics": [topic("Spanner sizes").model_dump()]}
    assert StarterTopicList.model_validate(one).asked == []
    with pytest.raises(ValidationError):
        TopicList.model_validate(one | {"asked": []})


def with_starter(areas: list[PlanArea]) -> list[PlanArea]:
    areas[0].kind = "starter"
    return areas


def test_starter_topics_are_ranked_after_the_subject_and_are_never_must_know():
    areas = with_starter(plan([("t001", "foundation", []), ("t002", "foundation", []), ("t003", "foundation", [])],
                              [("t004", "core", ["t003"]), ("t005", "core", []), ("t006", "core", []), ("t007", "core", []),
                               ("t008", "core", [])]))
    picks = [GroupPick(group="g1", most=["t001", "t004"], least=["t007", "t008"])]
    planner.set_priority(areas, picks, must_share=0.4)
    topics = {t.id: t for t in planner.topics_of(areas)}
    assert {i for i, t in topics.items() if t.must_know} == {"t004", "t005"}           # 40% of the 5 subject topics
    assert [topics[i].rank for i in ("t003", "t001", "t002")] == [6, 7, 8]             # the needed one first
    assert topics["t003"].needed_first and topics["t001"].score == 0


def test_the_hour_limit_takes_starter_topics_first_even_needed_ones():
    areas = with_starter(plan([("t001", "foundation", []), ("t002", "foundation", [])],
                              [("t003", "core", ["t001"]), ("t004", "advanced", [])]))
    planner.set_priority(areas, [], must_share=0.0001)
    everything = planner.planned_minutes(areas, MINUTES)
    fitted, dropped = planner.fit_to_hours(areas, max_hours=(everything - 33) / 60, minutes_by_level=MINUTES)
    assert [t.id for t in dropped] == ["t002"]                                          # the lowest ranked starter topic
    fitted, dropped = planner.fit_to_hours(areas, max_hours=0.1, minutes_by_level=MINUTES)
    assert [t.id for t in dropped] == ["t002", "t001", "t004"] and ids(fitted) == ["t003"]
    assert fitted[0].topics[0].needs == [] and areas[1].topics[0].needs == ["t001"]     # the link goes, only in the fitted plan
    planner.to_outline(fitted, minutes_by_level=MINUTES)


def test_a_beginner_keeps_the_starter_topics_that_a_kept_topic_needs():
    areas = with_starter(plan([("t001", "foundation", []), ("t002", "foundation", []), ("t003", "foundation", [])],
                              [("t004", "core", ["t001"]), ("t005", "advanced", ["t003"])]))
    planner.set_priority(areas, [], must_share=0.0001)
    fitted, dropped = planner.fit_to_hours(areas, max_hours=0.1, minutes_by_level=MINUTES, keep_needed_starters=True)
    assert [t.id for t in dropped] == ["t002", "t005", "t003"]                           # t003 goes once nothing kept needs it
    assert ids(fitted) == ["t001", "t004"] and fitted[1].topics[0].needs == ["t001"]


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
    assert (settings.priority_rounds, settings.priority_group_size, settings.strong_try_seconds) == (6, 6, 240)
    assert (settings.starter_areas, settings.starter_topics, settings.beginner_starter_areas, settings.beginner_starter_topics) == (1, 5, 2, 10)
    assert (settings.editor_repeat_similarity, settings.editor_repeat_share, settings.editor_off_subject_share,
            settings.editor_removed_share, settings.editor_unlink_share) == (0.79, 0.35, 0.1, 0.4, 0.25)
    assert (settings.editor_area_keep_share, settings.editor_area_keep_topics, settings.editor_max_missing) == (0.4, 3, 20)
