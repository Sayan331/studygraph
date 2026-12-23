"""
test_timing.py - study time comes from real video, reading and questions; an unprepared concept is an estimate and says so.
"""
from app.algorithms.timing import study_time


def built(**kw):
    args = dict(level="core", built=True, watch_minutes=0.0, note_words=0, has_article=False, questions=0)
    return study_time(**{**args, **kw})


def test_the_time_of_a_prepared_concept_is_the_sum_of_its_real_parts():
    t = built(watch_minutes=2.7, questions=4)           # 2.7 x 1.5 = 4.05 -> 4, plus 4 questions x 3
    assert (t.minutes, t.estimate, t.label) == (16, False, "16 min")
    assert t.detail == "2.7 min of video (4 with pauses and notes), 12 min on interview questions."


def test_the_planners_guess_and_practice_time_never_appear():
    t = built(watch_minutes=2.7, questions=4)
    assert "practice" not in t.detail and "estimate" not in t.label.lower()


def test_a_note_is_timed_from_its_words():
    t = built(note_words=300, questions=2)              # 300 / 200 x 1.3 = 1.95 -> 2
    assert t.minutes == 8 and "2 min reading the note" in t.detail


def test_an_article_of_unknown_length_makes_the_total_a_floor():
    t = built(has_article=True, questions=3)
    assert t.label == "at least 9 min"
    assert t.detail == "9 min on interview questions, plus reading the linked article (its length is not measured)."


def test_a_concept_with_nothing_to_time_says_so():
    assert built().label == "time not measured"
    assert built(has_article=True).label == "time not measured"


def test_an_unprepared_concept_is_marked_as_an_estimate_by_level():
    for level, minutes in (("foundation", 33), ("core", 42), ("advanced", 54)):
        t = study_time(level=level, built=False, watch_minutes=0.0, note_words=0, has_article=False, questions=4)
        assert (t.minutes, t.estimate, t.label) == (minutes, True, f"about {minutes} min (estimate)")
        assert "not prepared yet" in t.detail
