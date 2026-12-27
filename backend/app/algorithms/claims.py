"""
claims.py - removes sentences that claim something the learner's project does not show (pure functions).

Why this file exists:
- A learner may repeat these answers in an interview. A made-up "we measured 40% faster" would be caught by the first follow-up question and
  is worse than no answer.
- The model is told not to invent; this code does not rely on that. A sentence is removed when it has a number, a "we measured" style claim
  or (without a stated reason) a "we chose this because" claim that the project's files and the learner's own words do not contain.
- It errs towards removing: a lost sentence costs little, an invented one costs an interview.
- It cannot catch every invented statement written without a number or one of these phrases. The screen never says the answers are verified.
"""
import re
from dataclasses import dataclass

_NUMBER = re.compile(r"(?<![A-Za-z0-9_.\-/])\$?(\d+(?:[,_]\d{3})*(?:\.\d+)?)\s*(%|percent\b|x\b|times\b|ms\b|milliseconds\b|k\b|million\b|billion\b)?", re.IGNORECASE)
_UNITS = {"percent": "%", "times": "x", "milliseconds": "ms"}
_NOT_A_CLAIM = re.compile(r"\bO\([^()]*(?:\([^()]*\))?[^()]*\)|\b(?:HTTP|status(?: code)?|port)\s+\d+", re.IGNORECASE)
_SPELLED = re.compile(r"\b(?:(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
                      r"ninety)(?:[ \-](?:one|two|three|four|five|six|seven|eight|nine))?|hundreds? of|thousands? of|millions? of)\s+"
                      r"(?:percent|times|x|milliseconds|seconds|minutes|hours|users|requests|customers)\b"
                      r"|\b(?:twice|half) (?:as (?:fast|slow|long|much)|the (?:time|latency|cost|memory))\b|\b(?:doubled|tripled|halved)\b", re.IGNORECASE)
_WE = r"\b(?:we|i)(?:'ve|'d| have| had| also)?\s+(?:\w+ly\s+)?"
_EVENT = re.compile(_WE + r"(?:measured|benchmarked|observed|noticed|saw|found|profiled|load[\- ]tested|stress[\- ]tested|deployed|ran|tried|experienced|hit)\b"
                    r"|\bour (?:users|customers|benchmarks?|production|measurements|load tests?|traffic)\b"
                    r"|\b(?:benchmarks?|measurements|profiling) (?:showed|revealed|confirmed)\b|\busers (?:reported|complained|noticed)\b"
                    r"|\bin (?:our )?production\b", re.IGNORECASE)
_TESTED = re.compile(_WE + r"(?:tested|wrote (?:unit |integration )?tests?|covered)\b|\bour (?:unit |integration )?tests?\b|\bthe test suite\b", re.IGNORECASE)
_REASONED = re.compile(_WE + r"(?:chose|picked|decided|went with|selected|opted|preferred)\b|\bthe reason (?:was|we|i|for (?:this|that) choice)\b"
                       r"|\bour reason\b|\b(?:was|were) (?:chosen|picked|selected) (?:because|for|to)\b", re.IGNORECASE)
_MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"(?:https?://|www\.)[^\s)\]>\"']+", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])(?<!e\.g\.)(?<!i\.e\.)(?<!vs\.)\s+|\n+")


@dataclass
class Known:
    """What the project's text and the learner's words contain."""
    numbers: set[str]            # "40" and, for a unit, "40%"
    phrases: set[str]            # claim phrases written there, lowercase
    has_tests: bool = False


def _number(value: str) -> str:
    value = value.replace(",", "").replace("_", "")
    return value.rstrip("0").rstrip(".") if "." in value else value


def _numbers_in(text: str) -> list[tuple[str, str]]:
    return [(_number(m.group(1)), _UNITS.get((m.group(2) or "").lower(), (m.group(2) or "").lower())) for m in _NUMBER.finditer(text)]


def known_from(texts: list[str], has_tests: bool = False) -> Known:
    numbers: set[str] = set()
    phrases: set[str] = set()
    for text in texts:
        for value, unit in _numbers_in(text):
            numbers.add(value)
            if unit:
                numbers.add(value + unit)
        for value in re.findall(r"\d+(?:\.\d+)?", text):      # also the 8000 of "port=8000" and the 384 of "vector(384)"
            numbers.add(_number(value))
        for pattern in (_EVENT, _REASONED, _TESTED, _SPELLED):
            phrases.update(m.group().lower() for m in pattern.finditer(text))
    return Known(numbers, phrases, has_tests)


def _number_ok(value: str, unit: str, known: Known) -> bool:
    if unit in ("%", "x", "ms", "k", "million", "billion"):
        return value + unit in known.numbers          # "40%" needs 40% written there, not just a 40 somewhere
    return value in ("0", "1", "2") or value in known.numbers


def allowed(sentence: str, known: Known, *, reason_known: bool) -> bool:
    plain = _NOT_A_CLAIM.sub(" ", sentence)
    if not all(_number_ok(value, unit, known) for value, unit in _numbers_in(plain)):
        return False
    for pattern in (_SPELLED, _EVENT):
        if any(m.group().lower() not in known.phrases for m in pattern.finditer(plain)):
            return False
    if not known.has_tests and any(m.group().lower() not in known.phrases for m in _TESTED.finditer(plain)):
        return False
    if not reason_known and any(m.group().lower() not in known.phrases for m in _REASONED.finditer(plain)):
        return False
    return True


def clean(text: str, known: Known, *, reason_known: bool = False) -> tuple[str, bool]:
    """(the text without the sentences that claim too much and without links, whether a sentence was removed)."""
    text = _URL.sub("", _MARKDOWN_LINK.sub(r"\1", text))
    sentences = [s.strip() for s in _SENTENCE.split(text) if s.strip()]
    kept = [s for s in sentences if allowed(s, known, reason_known=reason_known)]
    return " ".join(" ".join(kept).split()), len(kept) != len(sentences)
