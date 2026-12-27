"""
personal.py - fits a copied prepared subject to one learner: which topics move up, which are added, in what order (pure functions).

Why this file exists:
- A prepared subject is the same for everyone. The model may say which of its topics a job or project asks for, and which are missing; code
  checks every one of those against the learner's own words and the subject's topics, and keeps at most 10 of each.
- Nothing of the prepared subject is removed or made less important. "Needs first" links always win over "moved up".

Things a beginner may find surprising:
- A topic the learner says they know is only MARKED. It is not ticked or removed: saying you know something is not the same as being able to
  answer questions about it.
"""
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
    needs: tuple[str, ...]          # ids of the subject's topics
    why: Why


@dataclass
class Checked:
    raised: dict[str, Why] = field(default_factory=dict)          # topic id -> why
    added: list[Extra] = field(default_factory=list)
    dropped: int = 0


def _why(quote: str, texts: list[Source]) -> Why | None:
    where = find_quote(quote, texts)
    return None if where is None else Why(where.reason_from, " ".join(quote.split()).strip(" \"'")[:300], where.project)


def check(answer: PersonalAnswer, *, topics: dict[str, str], texts: list[Source], max_raised: int, max_added: int) -> Checked:
    """`topics`: {id: title} of the subject. Keeps only entries whose words are in the form and whose topics exist."""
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
    """{concept slug: the learner's words} for topics whose title is one they say they know. `topics`: (slug, title)."""
    said = {name_key(k): k for k in known_topics if name_key(k)}
    return {slug: said[name_key(title)] for slug, title in topics if name_key(title) in said}


def study_order(order: list[str], edges: list[tuple[str, str]], raised: set[str]) -> list[str]:
    """The order with the raised topics, and whatever they need, as early as the links allow; everything else keeps its old order."""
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
