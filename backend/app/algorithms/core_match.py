"""
core_match.py - whether a subject a learner names is a prepared subject, and which topics two cores both teach (pure functions).

Why this file exists:
- Code decides which core a name means; no model is asked. A wrong match is worse than a missed one, so a name is matched only when it IS one of
  the core's accepted names. Anything merely close is "unsure": the learner is asked, and without an answer the subject is planned separately.
- Two cores may teach the same topic. Code proposes such pairs; the owner decides each one before a core is published.

Things a beginner may find surprising:
- `name_key` makes "Operating Systems (OS)", "operating system" and "Operating-Systems" the same text.
- "Close" means: all the words of an accepted name are in the subject, with other words beside them ("Advanced SQL"), or the two names mean
  nearly the same according to the embedding model (the numbers come in as `closeness`).
"""
import re
from dataclasses import dataclass, field

from app.schemas.cores import CoreFile, TopicPair

_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_OTHER = re.compile(r"[^a-z0-9+#]+")                   # + and # stay: C++ and C# are not C


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("xes", "sses")):          # indexes, classes
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def name_key(name: str) -> str:
    """A subject name as it is compared: without brackets, lower case, no punctuation, singular words."""
    return " ".join(_singular(w) for w in _OTHER.sub(" ", _BRACKETS.sub(" ", name.lower())).split())


@dataclass(frozen=True)
class Match:
    kind: str                                          # "matched" | "unsure" | "none"
    subjects: tuple[str, ...] = ()                     # the one matched core, or the cores to ask about


def match(subject: str, cores: list[tuple[str, list[str]]], closeness: dict[str, float] | None = None, *, unsure_at: float = 1.1) -> Match:
    """`cores`: (subject id, accepted names). `closeness`: {accepted name: how alike it and `subject` mean, 0-1}; empty = words only."""
    asked = name_key(subject)
    words = set(asked.split())
    if not words:
        return Match("none")
    for core, names in cores:
        if any(name_key(name) == asked for name in names):
            return Match("matched", (core,))
    close = []
    for core, names in cores:
        extra_words = any(set(name_key(name).split()) <= words for name in names if name_key(name))
        if extra_words or any((closeness or {}).get(name, 0.0) >= unsure_at for name in names):
            close.append(core)
    return Match("unsure", tuple(close)) if close else Match("none")


@dataclass(frozen=True)
class Candidate:
    """A pair that looks like the same topic and has not been decided."""
    subject: str
    topic: str                                         # in the new core
    their_topic: str
    title: str
    their_title: str
    similarity: float


@dataclass
class OtherCore:
    subject: str
    topics: dict[str, str] = field(default_factory=dict)          # id -> title


def decided(core: CoreFile, other: str, theirs: list[TopicPair] = ()) -> set[tuple[str, str]]:
    """(topic of `core`, topic of `other`) pairs the owner has already decided, in this file or (`theirs`) in the other one."""
    mine = {(p.topic, p.their_topic) for p in [*core.same_as, *core.kept_apart] if p.subject == other}
    return mine | {(p.their_topic, p.topic) for p in theirs if p.subject == core.subject}


def overlap_texts(titles_and_lines: list[tuple[str, str]]) -> list[str]:
    """What is embedded for a topic: its title and its description."""
    return [f"{title}. {line}" for title, line in titles_and_lines]


def overlap_candidates(core: CoreFile, others: list[CoreFile], similarity: dict[tuple[str, str, str], float], *, at: float) -> list[Candidate]:
    """Every undecided pair with equal titles or meaning at least `at` alike. `similarity`: {(topic, other subject, their topic): 0-1}."""
    out = []
    for other in others:
        done = decided(core, other.subject, [*other.same_as, *other.kept_apart])
        for mine in core.concepts:
            for theirs in other.concepts:
                if (mine.id, theirs.id) in done:
                    continue
                alike = similarity.get((mine.id, other.subject, theirs.id), 0.0)
                if name_key(mine.title) == name_key(theirs.title) or alike >= at:
                    out.append(Candidate(other.subject, mine.id, theirs.id, mine.title, theirs.title, alike))
    return sorted(out, key=lambda c: (-c.similarity, c.subject, c.topic, c.their_topic))
