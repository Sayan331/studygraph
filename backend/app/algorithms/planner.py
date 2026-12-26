"""
planner.py - everything in the area-by-area planner that code decides (pure functions: no model, no database, no network).

Why this file exists: the models judge (which areas, which topics, which pairs are one lesson, what matters most) and this
file does the rest, so it can be tested with hand-written answers. In the order the planner uses it:
  1. build_areas / add_topics : ids, names without "Introduction to", equal names removed, `needs` kept only when it points back. Called
                                a second time for the independent course list, which adds what the first list does not name.
  2. place_added              : each added topic goes beside the topic of its area that it is most like.
  3. nearest_pairs / apply_merge : which pairs the model should compare, and which of its verdicts are safe to apply.
  4. apply_links              : links between areas, only from an earlier topic to a later one.
  5. make_groups / set_priority : small groups for the model to choose from, then a rank; the top 40% are must-know.
  6. fit_to_hours             : the interview-ready plan is at most so many hours, and a core topic is never dropped to get there.
  7. to_outline               : the same graph shape the rest of the app already saves and draws.

One plan covers ONE subject. Every function works on that subject's list of areas.

The "flat order" below means the areas in order and the topics inside them in order. Links only ever point forward in it, so there can be no loop.
"""
import random
import re
import unicodedata
from math import ceil, sumprod

from app.schemas.graph import Edge, Module, OutlineConcept
from app.schemas.planner import (
    Area, CourseTopic, GroupPick, Need, Pair, PairVerdict, PlanArea, PlanTopic, PlannedOutline,
)

LEVEL_ORDER = {"core": 0, "foundation": 1, "advanced": 2}     # breaks ties in the ranking: the main material before the prerequisites
FILLER_PREFIX = re.compile(r"^\s*(introduction to|overview of|basics of|fundamentals of)\s+(the\s+)?", re.IGNORECASE)
# Words that do not change which topic is meant, and words that make the ORDER of a name matter ("rows to columns"). "a" is not a joining
# word here: in a name it can be the name itself ("A* search", "Grade A").
ORDER_FREE_WORDS = frozenset("an the and or of in on for vs versus with".split())
DIRECTION_WORDS = frozenset("to from into before after over without".split())


def topics_of(areas: list[PlanArea]) -> list[PlanTopic]:
    """Every topic in flat order."""
    return [t for a in areas for t in a.topics]


# ---------- Names ----------

def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+[+#]*", text.lower())          # keeps "c++", "c#" and "b+"


def _drop_acronyms(name: str) -> str:
    """"Domain Name System (DNS)" -> "Domain Name System". Only a bracket that spells the initials of the words before it goes:
    "Scheduling (FIFO)" and "Scheduling (LRU)" are two different topics."""
    out = name
    for found in reversed(list(re.finditer(r"\s*\(([A-Za-z]{2,8})[s]?\)", name))):
        letters = found.group(1).lower()
        before = _words(name[:found.start()])[-len(letters):]
        if len(before) == len(letters) and "".join(w[0] for w in before) == letters:
            out = out[:found.start()] + out[found.end():]
    return out


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def name_key(name: str) -> str:
    """Two names with the same key are the same topic: case, punctuation, a plural s and a spelled-out acronym do not count. Nor does the
    order of the words ("Fitting and Pricing" = "Pricing and Fitting"), unless the name has a word that gives it a direction."""
    words = _words(_drop_acronyms(name))
    if DIRECTION_WORDS.isdisjoint(words):
        return " ".join(sorted(_singular(w) for w in words if w not in ORDER_FREE_WORDS) or words)
    return " ".join(_singular(w) for w in words)


def numbers_differ(first: str, second: str) -> bool:
    """"Layer 4 load balancing" and "Layer 7 load balancing" look alike and are not one topic."""
    return sorted(re.findall(r"\d+", first)) != sorted(re.findall(r"\d+", second))


def strip_filler_prefix(name: str) -> str:
    """"Introduction to Gears" -> "Gears". Done in code, so the model is not asked to rewrite a whole list for one word."""
    rest = FILLER_PREFIX.sub("", name).strip()
    return rest[0].upper() + rest[1:] if len(rest) >= 2 else name.strip()


# ---------- Areas and topics ----------

def build_areas(areas: list[Area]) -> list[PlanArea]:
    """The model's areas with ids. Two areas with one name become one."""
    built: list[PlanArea] = []
    seen: set[str] = set()
    for area in areas:
        if name_key(area.name) in seen:
            continue
        seen.add(name_key(area.name))
        built.append(PlanArea(id=f"a{len(built) + 1}", name=area.name.strip(), line=area.line.strip()))
    return built


def _next_id(areas: list[PlanArea]) -> int:
    return 1 + max((int(t.id[1:]) for t in topics_of(areas)), default=0)


def add_topics(areas: list[PlanArea], written: list[list[CourseTopic]], *, second: bool = False) -> list[str]:
    """Put each area's topics into the plan (written[i] belongs to areas[i]), at the end of the area. A name that is already in the plan is
    not added again, and a need that named it points to the one kept. A need is kept only if it names a topic written earlier in the SAME
    answer for the same area. `second` = these come from the independent course list (no needs there), and are marked so.
    Returns what was removed, for the log."""
    seen: dict[str, tuple[str, str]] = {name_key(t.name): (t.id, a.name) for a in areas for t in a.topics}
    number = _next_id(areas)
    removed: list[str] = []
    for area, topics in zip(areas, written, strict=True):
        here: dict[str, str] = {}
        for topic in topics:
            name = strip_filler_prefix(topic.name)
            key = name_key(name)
            if key in seen:
                removed.append(f"'{name}' in {area.name} (already in {seen[key][1]})")
                here[key] = here[name_key(topic.name)] = seen[key][0]
                continue
            needs = [here[k] for k in (name_key(strip_filler_prefix(n)) for n in getattr(topic, "needs", [])) if k in here]
            new_id = f"t{number:03d}"
            number += 1
            area.topics.append(PlanTopic(id=new_id, name=name, line=topic.line.strip(), level=topic.level, type=topic.type,
                                         needs=list(dict.fromkeys(needs)), from_second=second))
            seen[key] = (new_id, area.name)
            here[key] = here[name_key(topic.name)] = new_id
    return removed


def _similarity(first: list[float], second: list[float]) -> float:
    return sumprod(first, second) / ((sumprod(first, first) ** 0.5 or 1.0) * (sumprod(second, second) ** 0.5 or 1.0))


def place_added(areas: list[PlanArea], vectors: list[list[float]]) -> None:
    """Move the topics added from the second list to where they are taught: a foundation topic after the area's last foundation topic, any
    other one right after the topic of the first list that it is most like. `vectors` = one per topic, in the order of `pair_texts`."""
    topics = topics_of(areas)
    if len(vectors) != len(topics):
        raise ValueError(f"{len(topics)} topics but {len(vectors)} vectors")
    vector = {t.id: v for t, v in zip(topics, vectors)}
    for area in areas:
        first = [t for t in area.topics if not t.from_second]
        order = list(first)
        behind: dict[str, str] = {}                          # added topic -> the first-list topic it was put behind
        for topic in (t for t in area.topics if t.from_second):
            if topic.level == "foundation" or not first:
                last = max((n for n, t in enumerate(order) if t.level == "foundation"), default=-1)
                order.insert(last + 1 if first else len(order), topic)
                continue
            near = max(first, key=lambda t: (_similarity(vector[topic.id], vector[t.id]), -first.index(t)))
            at = order.index(near) + 1
            while at < len(order) and behind.get(order[at].id) == near.id:       # keeps the list's own order behind one topic
                at += 1
            order.insert(at, topic)
            behind[topic.id] = near.id
        area.topics = order


# ---------- Merge ----------

def pair_texts(areas: list[PlanArea]) -> list[str]:
    """What to embed, one text per topic in flat order."""
    return [f"{t.name}: {t.line}" for t in topics_of(areas)]


def nearest_pairs(areas: list[PlanArea], vectors: list[list[float]], *, neighbours: int) -> list[Pair]:
    """Each topic with the `neighbours` topics most like it (by their vectors, one per topic in the order of `pair_texts`), every pair once,
    the most alike first. So the number of pairs grows with the plan, and no topic goes without being compared."""
    rows = [(a.id, t.id) for a in areas for t in a.topics]
    if len(vectors) != len(rows):
        raise ValueError(f"{len(rows)} topics but {len(vectors)} vectors")
    norms = [sumprod(v, v) ** 0.5 or 1.0 for v in vectors]
    similar: list[list[tuple[float, int]]] = [[] for _ in rows]
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            similarity = sumprod(vectors[i], vectors[j]) / (norms[i] * norms[j])
            similar[i].append((similarity, j))
            similar[j].append((similarity, i))
    chosen: dict[tuple[int, int], float] = {}
    for i, others in enumerate(similar):
        for similarity, j in sorted(others, key=lambda p: (-p[0], p[1]))[:neighbours]:
            chosen[min(i, j), max(i, j)] = similarity
    ordered = sorted(chosen.items(), key=lambda p: (-p[1], p[0]))
    return [Pair(pair=n, first=rows[i][1], second=rows[j][1], similarity=round(s, 3), across=rows[i][0] != rows[j][0])
            for n, ((i, j), s) in enumerate(ordered, start=1)]


def pairs_block(areas: list[PlanArea], pairs: list[Pair]) -> str:
    by_id = {t.id: t for t in topics_of(areas)}
    text = "\n".join(f"{p.pair}\nfirst: {by_id[p.first].name}: {by_id[p.first].line}\n"
                     f"second: {by_id[p.second].name}: {by_id[p.second].line}" for p in pairs)
    return f"<pairs>\n{text}\n</pairs>"


def apply_merge(areas: list[PlanArea], pairs: list[Pair], verdicts: list[PairVerdict]) -> tuple[list[str], list[str]]:
    """Remove the topic a verdict says is covered by the other. A verdict is applied only if it agrees with itself (`left_over` says nothing
    is left) and the two names have the same numbers; otherwise both topics stay, because a wrongly removed topic is a hole in the plan.
    When the two are one lesson ("same"), the topic of the first list stays.
    Needs of a removed topic move to the kept one. Returns (removed, refused)."""
    by_id = {t.id: t for t in topics_of(areas)}
    asked = {p.pair: p for p in pairs}
    gone: dict[str, str] = {}
    removed: list[str] = []
    refused: list[str] = []
    for v in sorted(verdicts, key=lambda x: x.pair):
        if v.verdict == "different" or v.pair not in asked:
            continue
        first, second = by_id[asked[v.pair].first], by_id[asked[v.pair].second]
        label = f"pair {v.pair} '{first.name}' / '{second.name}': {v.verdict}"
        if not v.left_over.strip().lower().startswith("nothing"):
            refused.append(f'{label} but left_over "{v.left_over}"')
            continue
        if numbers_differ(first.name, second.name):
            refused.append(f"{label} but the numbers in the names differ")
            continue
        swapped = v.verdict == "first_inside_second" or (v.verdict == "same" and first.from_second and not second.from_second)
        keep, drop = (second, first) if swapped else (first, second)
        if keep.id in gone or drop.id in gone:
            continue
        gone[drop.id] = keep.id
        removed.append(f"'{drop.name}' into '{keep.name}' ({v.verdict})")

    def kept(topic_id: str) -> str:
        while topic_id in gone:
            topic_id = gone[topic_id]
        return topic_id

    for area in areas:
        area.topics = [t for t in area.topics if t.id not in gone]
    position = {t.id: n for n, t in enumerate(topics_of(areas))}
    for topic in topics_of(areas):
        moved = (kept(n) for n in topic.needs)
        topic.needs = list(dict.fromkeys(n for n in moved if position[n] < position[topic.id]))     # only if it still comes earlier
    areas[:] = [a for a in areas if a.topics]
    return removed, refused


# ---------- Links between areas ----------

def links_block(areas: list[PlanArea]) -> str:
    """The plan and its foundation ids, as the links prompt reads them."""
    rows = "\n".join(f"{t.id} | {a.name} | {t.name}: {t.line}" for a in areas for t in a.topics)
    foundation = ", ".join(t.id for t in topics_of(areas) if t.level == "foundation")
    return f"<topics>\n{rows}\n</topics>\n<foundation>{foundation}</foundation>"


def apply_links(areas: list[PlanArea], answers: list[Need]) -> tuple[int, int]:
    """"Topic X is needed by Y, Z" becomes a need of Y and Z. Kept only if X is a foundation topic (the only ones asked about) and comes
    before them. Returns (links added, links refused)."""
    by_id = {t.id: t for t in topics_of(areas)}
    position = {topic_id: n for n, topic_id in enumerate(by_id)}
    added = refused = 0
    for answer in answers:
        source = by_id.get(answer.id)
        for target in dict.fromkeys(answer.needed_by):
            if source is None or source.level != "foundation" or target not in by_id or position[target] <= position[source.id]:
                refused += 1
            elif source.id not in by_id[target].needs:
                by_id[target].needs.append(source.id)
                added += 1
    return added, refused


# ---------- Priority ----------

def make_groups(ids: list[str], *, rounds: int, size: int, seed: int = 25) -> dict[str, list[str]]:
    """Shuffle the whole subject into groups of about `size`, `rounds` times over, so every topic is compared with topics of other areas.
    No group has fewer than 4 topics, because the model must name 2 to keep and 2 to leave out. Fewer than 4 topics in all = no groups."""
    if len(ids) < 4:
        return {}
    rng = random.Random(seed)
    count = max(1, min(ceil(len(ids) / size), len(ids) // 4))
    groups: dict[str, list[str]] = {}
    for _ in range(rounds):
        order = ids[:]
        rng.shuffle(order)
        for i in range(count):
            groups[f"g{len(groups) + 1}"] = order[i::count]
    return groups


def groups_block(areas: list[PlanArea], groups: dict[str, list[str]]) -> str:
    by_id = {t.id: t for t in topics_of(areas)}
    text = "\n".join(f"{g}\n" + "\n".join(f"{i} | {by_id[i].name}: {by_id[i].line}" for i in ids) for g, ids in groups.items())
    return f"<groups>\n{text}\n</groups>"


def set_priority(areas: list[PlanArea], picks: list[GroupPick], *, must_share: float) -> None:
    """Score each topic from the model's picks and rank the whole subject. Must-know = the first `must_share` of that ranking, nothing else.
    What a must-know topic needs and is not itself must-know is marked "needed first": it takes no must-know place, so a chain of
    prerequisites cannot push an important topic out."""
    topics = topics_of(areas)
    by_id = {t.id: t for t in topics}
    score = dict.fromkeys(by_id, 0)
    for group in picks:
        for topic_id in group.most:
            if topic_id in score:
                score[topic_id] += 1
        for topic_id in group.least:
            if topic_id in score:
                score[topic_id] -= 1
    position = {t.id: n for n, t in enumerate(topics)}
    ranked = sorted(topics, key=lambda t: (-score[t.id], LEVEL_ORDER[t.level], position[t.id]))
    must = {t.id for t in ranked[:int(len(topics) * must_share)]}
    needed = _with_needs(by_id, list(must)) - must
    for rank, topic in enumerate(ranked, start=1):
        topic.score, topic.rank = score[topic.id], rank
        topic.must_know, topic.needed_first = topic.id in must, topic.id in needed


def _with_needs(by_id: dict[str, PlanTopic], start: list[str]) -> set[str]:
    """The given topics and everything they need, directly or through other topics."""
    found: set[str] = set()
    todo = list(start)
    while todo:
        topic_id = todo.pop()
        if topic_id not in found:
            found.add(topic_id)
            todo += by_id[topic_id].needs
    return found


# ---------- Size ----------

def planned_minutes(areas: list[PlanArea], minutes_by_level: dict[str, int]) -> int:
    """The allowance for every topic, by level: study and questions, no practice time (the same figures the learner sees)."""
    return sum(minutes_by_level[t.level] for t in topics_of(areas))


def fit_to_hours(areas: list[PlanArea], *, max_hours: float, minutes_by_level: dict[str, int]) -> tuple[list[PlanArea], list[PlanTopic]]:
    """The interview-ready plan: a copy of `areas` cut down to at most `max_hours` of planned study. The hours are an upper limit and not a
    target, so a smaller plan is returned whole. Core topics, must-know topics and everything they need are never dropped: if those alone
    are longer than the limit, the plan stays longer. The rest goes from the least important up, and never a topic that a kept one needs.
    Returns (the fitted areas, the dropped topics). The input is not changed: it is the complete map."""
    fitted = [a.model_copy(deep=True) for a in areas]
    by_id = {t.id: t for t in topics_of(fitted)}
    position = {topic_id: n for n, topic_id in enumerate(by_id)}
    protected = _with_needs(by_id, [t.id for t in by_id.values() if t.level == "core" or t.must_know])
    total = planned_minutes(fitted, minutes_by_level)
    worst_first = sorted((t for t in by_id.values() if t.id not in protected), key=lambda t: (-(t.rank or 0), -position[t.id]))
    needed_by: dict[str, set[str]] = {topic_id: set() for topic_id in by_id}
    for topic in by_id.values():
        for need in topic.needs:
            needed_by[need].add(topic.id)
    dropped: list[PlanTopic] = []
    gone: set[str] = set()
    while total > max_hours * 60:
        topic = next((t for t in worst_first if t.id not in gone and needed_by[t.id] <= gone), None)
        if topic is None:
            break
        gone.add(topic.id)
        dropped.append(topic)
        total -= minutes_by_level[topic.level]
    for area in fitted:
        area.topics = [t for t in area.topics if t.id not in gone]
    return [a for a in fitted if a.topics], dropped


# ---------- The graph the app already knows ----------

def _slug(text: str, limit: int, fallback: str, taken: set[str], prefix: str = "") -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    stem = re.sub(r"[^a-z0-9]+", "-", plain).strip("-") or fallback
    slug, n = prefix + stem[:limit - len(prefix)].rstrip("-"), 1
    while slug in taken:
        n += 1
        tail = f"-{n}"
        slug = prefix + stem[:limit - len(prefix) - len(tail)].rstrip("-") + tail
    taken.add(slug)
    return slug


def to_outline(areas: list[PlanArea], *, minutes_by_level: dict[str, int]) -> tuple[PlannedOutline, dict[str, PlanTopic]]:
    """Areas become modules, topics become concepts, needs become prerequisite edges. Also returns {concept slug: topic}, so priority and
    rank can be saved beside each concept."""
    modules: list[Module] = []
    concepts: list[OutlineConcept] = []
    by_slug: dict[str, PlanTopic] = {}
    slug_of: dict[str, str] = {}
    module_slugs: set[str] = set()
    concept_slugs: set[str] = set()
    for area in (a for a in areas if a.topics):
        module = _slug(area.name, 40, "area", module_slugs)       # 40 leaves room for the topic's part of a concept slug
        modules.append(Module(slug=module, title=area.name[:120]))
        for topic in area.topics:
            slug = _slug(topic.name, 80, "topic", concept_slugs, prefix=f"{module}.")
            slug_of[topic.id] = slug
            by_slug[slug] = topic
            concepts.append(OutlineConcept(slug=slug, title=topic.name[:120], module=module, level=topic.level, summary=topic.line[:300],
                                           est_minutes=minutes_by_level[topic.level]))
    edges = [Edge(source=slug_of[need], target=slug_of[t.id], kind="prerequisite")
             for t in topics_of(areas) for need in t.needs if need in slug_of and t.id in slug_of]
    return PlannedOutline(modules=modules, concepts=concepts, edges=edges), by_slug


# ---------- What the model is told about the learner ----------

GOAL_LINES = {"placement": "placement interview", "job_switch": "interview for a job change", "curiosity": "learning out of curiosity"}


def intake_block(subject: str, *, goal: str, target_role: str = "", start: list[str] | None = None, known: list[str] | None = None) -> str:
    """The <intake> block of one subject. `start` = lines such as "Python: beginner"; `known` = topics the learner already knows.
    Angle brackets are removed from the learner's words, so they cannot close the block early."""
    def clean(text: str) -> str:
        return " ".join(text.replace("<", " ").replace(">", " ").split())

    goal_line = GOAL_LINES[goal] + (f" ({clean(target_role)})" if target_role.strip() else "")
    known_line = ", ".join(dict.fromkeys(clean(k) for k in known or [] if k.strip())) or "nothing in this subject"
    start_line = "; ".join(clean(s) for s in start or [] if s.strip()) or "not stated"
    return f"<intake>\nsubject: {clean(subject)}\ngoal: {goal_line}\nstart: {start_line}\nalready knows: {known_line}\n</intake>"
