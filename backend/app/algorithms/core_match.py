"""Match learner subjects to prepared cores."""
import re
from dataclasses import dataclass, field

from app.schemas.cores import CoreFile, TopicPair

_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_OTHER = re.compile(r"[^a-z0-9+#]+")                   # + and # stay: C++ and C# are not C


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("xes", "sses")):
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def name_key(name: str) -> str:
    return " ".join(_singular(w) for w in _OTHER.sub(" ", _BRACKETS.sub(" ", name.lower())).split())


@dataclass(frozen=True)
class Match:
    kind: str
    subjects: tuple[str, ...] = ()


def match(subject: str, cores: list[tuple[str, list[str]]], closeness: dict[str, float] | None = None, *, unsure_at: float = 1.1) -> Match:
    """Match a subject name against prepared cores."""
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
    """A possible match between two topics."""
    subject: str
    topic: str
    their_topic: str
    title: str
    their_title: str
    similarity: float


@dataclass
class OtherCore:
    subject: str
    topics: dict[str, str] = field(default_factory=dict)


def decided(core: CoreFile, other: str, theirs: list[TopicPair] = ()) -> set[tuple[str, str]]:
    mine = {(p.topic, p.their_topic) for p in [*core.same_as, *core.kept_apart] if p.subject == other}
    return mine | {(p.their_topic, p.topic) for p in theirs if p.subject == core.subject}


def overlap_texts(titles_and_lines: list[tuple[str, str]]) -> list[str]:
    return [f"{title}. {line}" for title, line in titles_and_lines]


def overlap_candidates(core: CoreFile, others: list[CoreFile], similarity: dict[tuple[str, str, str], float], *, at: float) -> list[Candidate]:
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
