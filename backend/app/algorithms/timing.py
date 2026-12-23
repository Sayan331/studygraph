"""
timing.py - how much study time a concept holds, and the words the learner sees for it (pure functions).

Why this file exists: the planner guesses a number of minutes for each concept before any video is known, so that number must not be shown as study
time. What the learner sees is worked out here from real things:
- Before a concept is prepared: a fixed planning allowance by level, always marked "(estimate)".
- After it is prepared: the chosen video (longer than its running time, for pausing and notes), the words of a written note, and time to answer
  each interview question.
Nothing is added for practice: the app has no practice material yet. An article's length is not known (only its link is stored), so it is not
guessed: the label says it is not measured and the total leaves it out. The numbers are assumptions kept in config/limits.yaml (`study_time`).
"""
from dataclasses import dataclass

from app.limits import StudyTimeLimits, get_limits


@dataclass(frozen=True)
class StudyTime:
    minutes: int
    estimate: bool          # True = a planning allowance, not measured from resources
    label: str              # short, shown beside the concept
    detail: str             # one sentence saying what the number is made of


def _fmt(minutes: float) -> str:
    return f"{minutes:.1f}".rstrip("0").rstrip(".")


def _whole(minutes: float) -> int:
    """Nearest whole minute, halves up; anything above zero counts as at least 1."""
    return max(1, int(minutes + 0.5)) if minutes > 0 else 0


def study_time(*, level: str, built: bool, watch_minutes: float, note_words: int, has_article: bool, questions: int,
               limits: StudyTimeLimits | None = None) -> StudyTime:
    limits = limits or get_limits().study_time
    if not built:
        minutes = limits.planned_minutes[level]
        return StudyTime(minutes, True, f"about {minutes} min (estimate)",
                         "Estimate only: this concept is not prepared yet. Its time is worked out from the real video and reading once it is.")
    parts: list[str] = []
    total = 0
    if watch_minutes > 0:
        video = _whole(watch_minutes * limits.video_factor)
        total += video
        parts.append(f"{_fmt(watch_minutes)} min of video ({video} with pauses and notes)")
    if note_words > 0:
        reading = _whole(note_words / limits.reading_words_per_minute * limits.technical_reading_factor)
        total += reading
        parts.append(f"{reading} min reading the note")
    if questions > 0:
        answering = _whole(questions * limits.minutes_per_question)
        total += answering
        parts.append(f"{answering} min on interview questions")
    unmeasured = has_article and watch_minutes <= 0             # articles are only shown on a concept with no video
    detail = ", ".join(parts)
    if unmeasured:
        left_out = "Not in the total: reading the linked article."
        counted = " and ".join(name for name, present in (("note", note_words > 0), ("questions", questions > 0)) if present)
        label = "Article (reading time not measured)" + (f" + {total} min of {counted}" if total else "")
        return StudyTime(total, False, label, f"{detail}. {left_out}" if detail else left_out)
    if total == 0:
        return StudyTime(0, False, "time not measured", "Nothing to time yet.")
    return StudyTime(total, False, f"{total} min", f"{detail}.")
