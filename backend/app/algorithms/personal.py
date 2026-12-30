"""Adapt a prepared subject to one learner."""
from dataclasses import dataclass, field

from app.algorithms.core_match import name_key
from app.algorithms.subjects import Source, find_quote, valid_name
from app.algorithms.toposort import topological_order
from app.schemas.subjects import PersonalAnswer

TITLE_MAX, TITLE_WORDS, NEEDS_MAX = 120, 14, 3
DEPTHS = ("foundation", "core", "advanced")


@dataclass(frozen=True)
class Why:
    reason_from: str
    quote: str
    project: str = ""

    def note(self, kind: str) -> dict:
        return {"kind": kind, "reason_from": self.reason_from, "quote": self.quote, "project": self.project}


@dataclass(frozen=True)
class Extra:
    title: str
    level: str
    needs: tuple[str, ...]
    why: Why


@dataclass
class Checked:
    raised: dict[str, Why] = field(default_factory=dict)
    added: list[Extra] = field(default_factory=list)
    dropped: int = 0


def _why(quote: str, texts: list[Source]) -> Why | None:
    where = find_quote(quote, texts)
    return None if where is None else Why(where.reason_from, " ".join(quote.split()).strip(" \"'")[:300], where.project)


def check(answer: PersonalAnswer, *, topics: dict[str, str], texts: list[Source], max_raised: int, max_added: int) -> Checked:
    out = Checked()
    for entry in answer.raised:
        topic, why = entry.topic.strip(), _why(entry.quote, texts)
        if topic in out.raised:
            continue
        if topic not in topics or why is None or len(out.raised) >= max_raised:
            out.dropped += 1
            continue
        out.raised[topic] = why
    taken = {name_key(title) for title in topics.values()}
    for entry in answer.added:
        title, why = valid_name(entry.title, words=TITLE_WORDS, length=TITLE_MAX), _why(entry.quote, texts)
        if title is None or why is None or name_key(title) in taken or len(out.added) >= max_added:
            out.dropped += 1
            continue
        taken.add(name_key(title))
        level = entry.level.strip().lower()
        needs = tuple(dict.fromkeys(n for n in entry.needs if n in topics))[:NEEDS_MAX]
        out.added.append(Extra(title, level if level in DEPTHS else "core", needs, why))
    return out


def known(topics: list[tuple[str, str]], known_topics: list[str]) -> dict[str, str]:
    said = {name_key(k): k for k in known_topics if name_key(k)}
    return {slug: said[name_key(title)] for slug, title in topics if name_key(title) in said}


def study_order(order: list[str], edges: list[tuple[str, str]], raised: set[str]) -> list[str]:
    before: dict[str, list[str]] = {}
    for source, target in edges:
        before.setdefault(target, []).append(source)
    first, todo = set(), list(raised)
    while todo:
        slug = todo.pop()
        if slug not in first:
            first.add(slug)
            todo.extend(before.get(slug, []))
    position = {slug: i for i, slug in enumerate(order)}
    inside = [(s, t) for s, t in edges if s in position and t in position]
    return topological_order(list(order), inside, priority=lambda slug: (slug not in first, position[slug]))
