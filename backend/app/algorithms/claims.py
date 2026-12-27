"""
claims.py - removes sentences that claim something the learner's project does not show (pure functions).

Why this file exists:
- A learner may repeat these answers in an interview. A made-up "we measured 40% faster" would be caught by the first follow-up question and
  is worse than no answer.
- The model is told not to invent; this code does not rely on that. A sentence is removed when it has a number or a "we measured" style claim
  that the project's files and the learner's own words do not contain. A "we chose this because" sentence stays only where a reason was really
  stated for that choice, and only if it shares words with that reason.
- It errs towards removing: a lost sentence costs little, an invented one costs an interview.
- It cannot catch every invented statement written without a number or one of these phrases. The screen never says the answers are verified.
"""
import re
from dataclasses import dataclass

_NUMBER = re.compile(r"(?<![A-Za-z0-9_.\-/])\$?(\d+(?:[,_]\d{3})*(?:\.\d+)?)\s*(%|percent\b|x\b|times\b|ms\b|milliseconds\b|k\b|million\b|billion\b)?", re.IGNORECASE)
_UNITS = {"percent": "%", "times": "x", "milliseconds": "ms"}
_NOT_A_CLAIM = re.compile(r"\bO\([^()]*(?:\([^()]*\))?[^()]*\)|\b(?:HTTP|status(?: code)?|port)\s+\d+"
                          # "ten times more data" asks about a bigger load; it is not a result
                          r"|\b(?:\d+|two|three|five|ten|twenty|fifty|a hundred|a thousand)\s*(?:x|times)\s+(?:more|as many|as much|the)\s+"
                          r"(?:data|notes|users|requests|traffic|load|files|documents|rows|questions|records)\b", re.IGNORECASE)
_SUPPOSING = re.compile(r"\b(?:if|would|could|suppose|imagine|what happens|what breaks)\b", re.IGNORECASE)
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
                       r"|\bour reason\b|\b(?:was|were) (?:chosen|picked|selected) (?:because|for|to)\b|"
                       # "I used a list because ..." gives a reason as much as "I chose a list" does
                       + _WE + r"(?:used|use|made|kept|keep|built|wrote|added|stored|put|avoided|skipped)\b[^.!?\n]*?"
                       r"\b(?:because|since|so that|in order to|to avoid|to keep)\b", re.IGNORECASE)
_BECAUSE = re.compile(r"\b(?:because|since|so that|in order to)\b", re.IGNORECASE)
_STOP = {"the", "and", "for", "was", "were", "its", "that", "this", "with", "not", "but", "are", "has", "had", "have", "they", "them", "would",
         "could", "very", "more", "most", "than", "then", "also", "just", "being", "which", "what", "when", "into", "from", "over", "only"}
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
        for pattern in (_EVENT, _TESTED, _SPELLED):
            phrases.update(m.group().lower() for m in pattern.finditer(text))
    return Known(numbers, phrases, has_tests)


def _number_ok(value: str, unit: str, known: Known) -> bool:
    if unit in ("%", "x", "ms", "k", "million", "billion"):
        return value + unit in known.numbers          # "40%" needs 40% written there, not just a 40 somewhere
    return value in ("0", "1", "2") or value in known.numbers


def _stems(text: str) -> set[str]:
    return {word[:5] for word in re.findall(r"[a-z0-9]{3,}", text.lower()) if word not in _STOP}


def _same_reason(sentence: str, claim: re.Match, reason: str) -> bool:
    """True if what the sentence gives as the reason shares words with the reason that was really stated."""
    because = _BECAUSE.search(sentence)
    said = _stems(sentence[because.end() if because else claim.end():])
    return not said or len(said & _stems(reason)) * 3 >= len(said)


def allowed(sentence: str, known: Known, *, reason: str = "", asking: bool = False) -> bool:
    plain = _NOT_A_CLAIM.sub(" ", sentence)
    supposing = asking and bool(_SUPPOSING.search(plain))        # a question may suppose any load: "what if a million people asked?"
    if not supposing and not all(_number_ok(value, unit, known) for value, unit in _numbers_in(plain)):
        return False
    for pattern in (_EVENT,) if supposing else (_SPELLED, _EVENT):
        if any(m.group().lower() not in known.phrases for m in pattern.finditer(plain)):
            return False
    if not known.has_tests and any(m.group().lower() not in known.phrases for m in _TESTED.finditer(plain)):
        return False
    return all(reason and _same_reason(plain, m, reason) for m in _REASONED.finditer(plain))


def clean(text: str, known: Known, *, reason: str = "", asking: bool = False) -> tuple[str, bool]:
    """(the text without the sentences that claim too much or carry a web address, whether a sentence was removed)."""
    text = _MARKDOWN_LINK.sub(r"\1", text)                  # [words](address) keeps its words
    sentences = [s.strip() for s in _SENTENCE.split(text) if s.strip()]
    kept = [s for s in sentences if not _URL.search(s) and allowed(s, known, reason=reason, asking=asking)]
    return " ".join(" ".join(kept).split()), len(kept) != len(sentences)
