"""
test_timing.py - the path view says how much of a concept's estimated time is video, and that the rest is practice and questions.
"""
from app.algorithms.timing import time_note


def test_a_normal_step_labels_the_rest_as_practice_and_interview_questions():
    note = time_note(watch_minutes=12.8, est_minutes=30, gap=False)
    assert note == "12.8 min of video in an estimated 30 min; the rest is practice and interview questions."


def test_video_longer_than_the_estimate_does_not_claim_negative_practice_time():
    note = time_note(watch_minutes=35.0, est_minutes=30, gap=False)
    assert "practice" not in note and note.startswith("35 min of video") and "30 min" in note


def test_a_gap_says_there_is_no_video_yet_and_keeps_the_estimate():
    assert time_note(0.0, 40, gap=True) == "No video found yet for this concept; estimated 40 min in total, all of it practice and reading."


def test_a_missing_estimate_is_handled():
    assert time_note(4.2, None, gap=False) == "4.2 min of video; the rest of the time is practice and interview questions."
    assert "estimated" not in time_note(0.0, None, gap=True)
