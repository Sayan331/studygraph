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


def test_an_article_of_unknown_length_is_named_and_left_out_of_the_total():
    t = built(has_article=True, questions=1)
    assert (t.minutes, t.label) == (3, "Article (reading time not measured) + 3 min of questions")
    assert t.detail == "3 min on interview questions. Not in the total: reading the linked article."
    assert "at least" not in t.label


def test_a_note_beside_an_article_is_counted_and_named():
    assert built(has_article=True, note_words=300, questions=2).label == "Article (reading time not measured) + 8 min of note and questions"
    assert built(has_article=True, note_words=300).label == "Article (reading time not measured) + 2 min of note"


def test_a_concept_with_nothing_to_time_says_so():
    assert built().label == "time not measured"
    assert built(has_article=True).label == "Article (reading time not measured)"
    assert built(has_article=True).detail == "Not in the total: reading the linked article."


def test_an_unprepared_concept_is_marked_as_an_estimate_by_level():
    for level, minutes in (("foundation", 33), ("core", 42), ("advanced", 54)):
        t = study_time(level=level, built=False, watch_minutes=0.0, note_words=0, has_article=False, questions=4)
        assert (t.minutes, t.estimate, t.label) == (minutes, True, f"about {minutes} min (estimate)")
        assert "not prepared yet" in t.detail
