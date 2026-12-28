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
- In an ANSWER a removed sentence is not just lost: a blank such as "[Your reason: why did you choose this?]" takes its place, so the learner sees
  what is missing and fills it with what is true. The same happens to "I did not ..." when nothing the learner wrote says so.
- A rewrite of the learner's own reason may only be a language edit (`only_edited`); otherwise their words are kept as typed.
"""
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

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
_EVENT = re.compile(_WE + r"(?:measured|benchmarked|observed|noticed|saw|found|profiled|load[\- ]tested|stress[\- ]tested|deployed|ran|tried|experienced|hit|considered|compared|evaluated)\b"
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
# The end of a sentence. The private-use characters stand for a blank that was set aside: a blank ends its sentence too.
_SENTENCE = re.compile(r"(?<=[.!?\ue000-\uf8ff])(?<!e\.g\.)(?<!i\.e\.)(?<!vs\.)\s+|\n+")

# ---------------------------------------------------------------- blanks the learner fills in

REASON_BLANK = "[Your reason: why did you choose this?]"
COMPARE_BLANK = "[Your reason: did you compare this with anything else?]"
NUMBER_BLANK = "[Your number: did you measure this, and what did you get?]"
CHECK_BLANK = "[Your answer: how did you check that this works?]"
EVENT_BLANK = "[Your answer: what did you see happen?]"
DID_BLANK = "[Your answer: what did you do here?]"
_BLANK = re.compile(r"\[\s*your\s+(reason|number|answer)\b\s*:?\s*([^\[\]]*)\]", re.IGNORECASE)
_DEFAULT_BLANK = {"reason": REASON_BLANK, "number": NUMBER_BLANK, "answer": DID_BLANK}

# "I did not ...", "we never ...", "... was not tested", "without measuring": statements that something was NOT done.
_NOT_DONE = re.compile(
    r"\b(?:i|we)(?:'ve|'d| have| had| also)?\s+(?:\w+ly\s+)?(?:did not|didn't|have not|haven't|had not|hadn't|never|could not|couldn't"
    r"|was not able to|wasn't able to|were not able to)\b"
    r"|\b(?:i|we)(?:'ve|'d)\s+(?:not|never)\b"
    r"|\b(?:was|were|has been|have been|had been)\s+(?:not|never)\s+(?:\w+ly\s+)?(?:measured|tested|compared|evaluated|benchmarked|considered"
    r"|tried|profiled|deployed|load[\- ]tested|checked|verified)\b"
    r"|\bno\s+(?:\w+\s+){0,2}?(?:tests?|benchmarks?|measurements?|profiling|comparisons?|evaluations?)\s+(?:was|were|has been|have been)\b"
    r"|\b(?:i|we)\b[^.!?\n]*?\bwithout\s+(?:\w+ly\s+)?(?:measuring|testing|comparing|evaluating|benchmarking|considering|trying|profiling)\b",
    re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:not|never|no|nor|without|cannot)\b|n't\b", re.IGNORECASE)


@dataclass
class Known:
    """What the project's text and the learner's words contain."""
    numbers: set[str]            # "40" and, for a unit, "40%"
    phrases: set[str]            # claim phrases written there, lowercase
    has_tests: bool = False
    absences: list[set[str]] = field(default_factory=list)      # the words of every sentence written there that says "not", "never", "no"


def _number(value: str) -> str:
    value = value.replace(",", "").replace("_", "")
    return value.rstrip("0").rstrip(".") if "." in value else value


def _numbers_in(text: str) -> list[tuple[str, str]]:
    return [(_number(m.group(1)), _UNITS.get((m.group(2) or "").lower(), (m.group(2) or "").lower())) for m in _NUMBER.finditer(text)]


def known_from(texts: list[str], has_tests: bool = False) -> Known:
    numbers: set[str] = set()
    phrases: set[str] = set()
    absences: list[set[str]] = []
    for text in texts:
        absences += [_stems(line) for line in _SENTENCE.split(text) if _NEGATION.search(line)]
        for value, unit in _numbers_in(text):
            numbers.add(value)
            if unit:
                numbers.add(value + unit)
        for value in re.findall(r"\d+(?:\.\d+)?", text):      # also the 8000 of "port=8000" and the 384 of "vector(384)"
            numbers.add(_number(value))
        for pattern in (_EVENT, _TESTED, _SPELLED):
            phrases.update(m.group().lower() for m in pattern.finditer(text))
    return Known(numbers, phrases, has_tests, absences)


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


# ---------------------------------------------------------------- answers: what is missing becomes a blank

def _absence_blank(sentence: str, known: Known) -> str:
    """"" unless the sentence says something was not done and nothing written in the project says the same; then the blank that replaces it."""
    match = _NOT_DONE.search(sentence)
    if not match:
        return ""
    rest = sentence[match.start():] if match.group().lower().startswith(("was ", "were ", "has ", "have ", "had ", "no ")) else sentence[match.end():]
    said = _stems(rest) - _stems(match.group()) or _stems(match.group())
    if any(len(said & written) * 3 >= len(said) * 2 for written in known.absences):
        return ""
    about = f"{match.group()} {rest}".lower()
    if re.search(r"measur|benchmark|profil", about):
        return NUMBER_BLANK
    if re.search(r"\btest|\bverif|\bcheck", about):
        return CHECK_BLANK
    if re.search(r"compar|consider|evaluat|\btri(?:ed|al)|\blook|\bexplor", about):
        return COMPARE_BLANK
    return DID_BLANK


def _claim_blank(sentence: str, known: Known, reason: str) -> str:
    """"" if the sentence claims nothing the project does not show; else the blank that says what is missing."""
    if blank := _absence_blank(sentence, known):
        return blank
    if allowed(sentence, known, reason=reason):
        return ""
    plain = _NOT_A_CLAIM.sub(" ", sentence)
    if any(not (reason and _same_reason(plain, m, reason)) for m in _REASONED.finditer(plain)):
        return REASON_BLANK
    if not all(_number_ok(value, unit, known) for value, unit in _numbers_in(plain)) or _SPELLED.search(plain):
        return NUMBER_BLANK
    if _TESTED.search(plain):
        return CHECK_BLANK
    return EVENT_BLANK


def answer(text: str, known: Known, *, reason: str = "") -> tuple[str, bool]:
    """(an answer in which every sentence that claims too much is replaced by a blank, whether anything was replaced or removed). A blank the
    model wrote itself is kept if it is one short question, else it becomes our own. A sentence with a web address is simply removed."""
    blanks: list[str] = []

    def aside(match: re.Match) -> str:
        kind, question = match.group(1).lower(), " ".join(match.group(2).split())
        fine = question.endswith("?") and len(question) <= 160 and not _URL.search(question) and allowed(question, known, asking=True)
        blanks.append(f"[Your {kind}: {question}]" if fine else _DEFAULT_BLANK[kind])
        return chr(0xE000 + len(blanks) - 1)

    text = _BLANK.sub(aside, _MARKDOWN_LINK.sub(r"\1", text[:6000]))
    out: list[str] = []
    changed = False
    for sentence in (s.strip() for s in _SENTENCE.split(text) if s.strip()):
        if _URL.search(sentence):
            changed = True
            continue
        words = re.sub(r"[\ue000-\uf8ff]", " ", sentence)
        blank = _claim_blank(words, known, reason) if words.strip() else ""
        if not blank:
            out.append(re.sub(r"[\ue000-\uf8ff]", lambda m: blanks[ord(m.group()) - 0xE000], sentence))
            continue
        changed = True
        out += [blanks[ord(c) - 0xE000] for c in sentence if "\ue000" <= c <= "\uf8ff"]
        out.append(blank)
    kept = [part for i, part in enumerate(out) if not (_BLANK.fullmatch(part) and part in out[:i])]
    return " ".join(" ".join(kept).split()), changed


# ---------------------------------------------------------------- "My real reason was": only a language edit

# Words a grammar fix may add or take away. Everything else must be in both texts.
_FREE = {"a", "an", "the", "and", "but", "so", "because", "since", "as", "that", "which", "this", "these", "those", "it", "its", "is", "are",
         "was", "were", "be", "been", "being", "am", "i", "we", "my", "our", "me", "us", "you", "to", "of", "in", "on", "at", "for", "with",
         "by", "then", "also", "when", "while", "there", "have", "has", "had", "do", "does", "did", "reason", "chose", "choose",
         # filler a spoken sentence loses
         "like", "basically", "actually", "just", "really", "um", "uh"}
_NEGATIVE = {"not", "no", "never", "nor", "without", "cannot", "nobody", "nothing", "none", "neither"}


def _words(text: str) -> list[str]:
    plain = text.lower().replace("\u2019", "'").replace("can't", "cannot").replace("won't", "will not").replace("n't", " not")
    return re.findall(r"[a-z0-9]+(?:[+#]+)?", plain.replace("'s", " ").replace("'", ""))


def _same_word(a: str, b: str) -> bool:
    """One word in another form ("look", "looked") or with a spelling slip put right ("sevrer", "server")."""
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    if len(short) < 3 or a[0] != b[0]:
        return False
    if len(short) >= 5 and short[:5] == long[:5]:
        return True
    if long.startswith(short) and long[len(short):] in ("s", "es", "d", "ed", "ing", "r", "er", "ly"):
        return True
    return len(short) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.8


def only_edited(own: str, new: str) -> bool:
    """True if `new` says no more and no less than `own`: the same words apart from grammar, the same numbers, the same number of "not"s.
    What it cannot see: the same words moved so that they mean something else, or a joining word that links two statements in a new way."""
    before, after = _words(own), _words(new)
    if not after or len(after) > len(before) * 1.5 + 8:
        return False
    if sum(w in _NEGATIVE for w in before) != sum(w in _NEGATIVE for w in after):
        return False
    if {w for w in before if w.isdigit()} != {w for w in after if w.isdigit()}:
        return False
    said = [w for w in before if w not in _FREE and w not in _NEGATIVE]
    written = [w for w in after if w not in _FREE and w not in _NEGATIVE]
    # looked up in every word of the other text, so that a misspelt small word ("becuase") may be put right
    return all(any(_same_word(w, o) for o in before) for w in written) and all(any(_same_word(o, w) for w in after) for o in said)
