"""Apply plan editor changes, and join topics that are the same lesson, within code limits."""
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from math import ceil, floor

from app.algorithms import planner
from app.algorithms.toposort import CycleError, topological_order
from app.limits import PlannerLimits
from app.schemas.planner import Editor, PlanArea, PlanTopic, SameLessons, is_only_filler


def headings_block(headings: dict[int, str]) -> str:
    rows = "\n".join(f"{n}. {text}" for n, text in headings.items())
    return f"<headings>\n{rows}\n</headings>"


def plan_block(areas: list[PlanArea]) -> str:
    rows: list[str] = []
    for area in areas:
        rows.append(f"{area.id} | {area.kind} | {area.name}")
        rows += [f"{t.id} | {t.level} | needs: {', '.join(t.needs) or '-'} | {t.name}: {t.line}" for t in area.topics]
    return "<plan>\n" + "\n".join(rows) + "\n</plan>"


@dataclass
class Changes:
    """Summary of plan editor changes."""

    repeats: list[str] = field(default_factory=list)
    off_subject: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    unlinked: list[str] = field(default_factory=list)
    lost_links: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    covered: dict[int, list[str]] = field(default_factory=dict)

    def record(self) -> dict:
        return {key: value for key, value in asdict(self).items() if key != "covered"}


def _most(share: float, total: int) -> int:
    return floor(share * total + 1e-9)


def _area_floor(area: PlanArea, limits: PlannerLimits) -> int:
    if area.kind == "starter":
        return 0
    return max(ceil(limits.editor_area_keep_share * len(area.topics) - 1e-9), min(limits.editor_area_keep_topics, len(area.topics)))


class _Links:
    """Prerequisite links while topics are merged: a removed topic's links, both ways, go to the one that is kept."""

    def __init__(self, topics: list[PlanTopic]) -> None:
        self.needs = {t.id: list(t.needs) for t in topics}
        self.into: dict[str, str] = {}

    def now(self, topic_id: str) -> str:
        while topic_id in self.into:
            topic_id = self.into[topic_id]
        return topic_id

    def merge(self, keep: str, drop: str) -> bool:
        """False, and nothing changed, if two topics would then need each other."""
        merged = {}
        for topic_id, needs in self.needs.items():
            if topic_id == drop:
                continue
            own = needs + self.needs[drop] if topic_id == keep else needs
            merged[topic_id] = list(dict.fromkeys(n for n in (keep if x == drop else x for x in own) if n != topic_id))
        try:
            topological_order(list(merged), [(need, topic_id) for topic_id, needs in merged.items() for need in needs])
        except CycleError:
            return False
        self.needs, self.into[drop] = merged, keep
        return True


def _reorder(areas: list[PlanArea]) -> None:
    """Every topic behind what it needs, as close to the order it had as possible. A topic stays in its area; if it needs one of a
    later area, the study order of the whole plan (built from the links) still puts that one first."""
    topics = planner.topics_of(areas)
    position = {t.id: n for n, t in enumerate(topics)}
    order = topological_order(list(position), [(need, t.id) for t in topics for need in t.needs], priority=lambda i: (position[i],))
    place = {topic_id: n for n, topic_id in enumerate(order)}
    for area in areas:
        area.topics.sort(key=lambda t: place[t.id])


def apply_editor(areas: list[PlanArea], answer: Editor, vectors: dict[str, list[float]], limits: PlannerLimits, *,
                 starter_limit: int) -> Changes:
    """Apply an editor answer within the planner limits."""
    done = Changes()
    topics = planner.topics_of(areas)
    by_id = {t.id: t for t in topics}
    position = {t.id: n for n, t in enumerate(topics)}
    area_of = {t.id: a for a in areas for t in a.topics}
    total = len(topics)
    next_number = 1 + max((int(t.id[1:]) for t in topics), default=0)

    for topic in topics:                                 # the lists only link backwards; anything else goes, so there is no circle
        for need in [n for n in topic.needs if n not in position or position[n] >= position[topic.id]]:
            topic.needs.remove(need)
            done.lost_links.append(f"'{topic.name}' no longer needs '{by_id[need].name if need in by_id else need}'")

    allowed = _most(limits.editor_unlink_share, sum(len(t.needs) for t in topics))
    for entry in answer.wrong_needs:
        topic = by_id.get(entry.topic)
        if topic is None or entry.need not in topic.needs:
            done.refused.append(f"unlink {entry.topic} from {entry.need}: there is no such link")
        elif len(done.unlinked) >= allowed:
            done.refused.append(f"unlink {entry.topic} from {entry.need}: over the limit of {allowed} links")
        else:
            topic.needs.remove(entry.need)
            done.unlinked.append(f"'{topic.name}' no longer needs '{by_id[entry.need].name}'")

    size = {a.id: len(a.topics) for a in areas}
    floor_of = {a.id: _area_floor(a, limits) for a in areas}
    most_removed = _most(limits.editor_removed_share, total)
    gone: dict[str, str | None] = {}

    def refusal(topic_id: str) -> str | None:
        area = area_of[topic_id]
        if len(gone) >= most_removed:
            return f"over the limit of {most_removed} removals"
        if size[area.id] <= floor_of[area.id]:
            return f"the area '{area.name}' must keep {floor_of[area.id]} topics"
        return None

    def remove(topic_id: str, kept: str | None) -> None:
        gone[topic_id] = kept
        size[area_of[topic_id].id] -= 1

    known = []
    for entry in answer.repeats:
        if entry.keep in by_id and entry.drop in by_id and entry.keep != entry.drop:
            known.append(entry)
        else:
            done.refused.append(f"repeat keep {entry.keep} drop {entry.drop}: unknown or equal ids")
    links = _Links(topics)
    kept_ids = {e.keep for e in known}                   # an id the editor keeps anywhere is never dropped
    scored = sorted(((planner._similarity(vectors[e.keep], vectors[e.drop]), e) for e in known),
                    key=lambda pair: (-pair[0], position[pair[1].drop], position[pair[1].keep]))
    most_repeats = _most(limits.editor_repeat_share, total)
    new_line: dict[str, str] = {}
    for similarity, entry in scored:
        keep, drop = by_id[entry.keep], by_id[entry.drop]
        label = f"'{drop.name}' into '{keep.name}' (alike {similarity:.3f})"
        if drop.id in kept_ids:
            why = "the topic to drop is kept in another entry"
        elif drop.id in gone:
            why = "the topic is already removed"
        elif similarity < limits.editor_repeat_similarity:
            why = "not alike enough"
        elif planner.numbers_differ(keep.name, drop.name):
            why = "the numbers in the names differ"
        elif len(done.repeats) >= most_repeats:
            why = f"over the limit of {most_repeats} repeats"
        else:
            why = refusal(drop.id)
            if not why and not links.merge(keep.id, drop.id):
                why = "the two would then need each other"
        if why:
            done.refused.append(f"repeat {label}: {why}")
            continue
        remove(drop.id, keep.id)
        done.repeats.append(label)
        line = entry.line.strip()
        if len(line) >= 10 and len(line) > len(new_line.get(keep.id, "")):
            new_line[keep.id] = line

    def now(topic_id: str) -> str | None:
        while topic_id in gone:
            topic_id = gone[topic_id]
            if topic_id is None:
                return None
        return topic_id

    teaching = {now(i) for c in answer.covered for i in c.topics if i in by_id} - {None}
    most_off = _most(limits.editor_off_subject_share, total)
    starter = planner.starter_ids(areas)
    for entry in answer.off_subject:
        topic = by_id.get(entry.id)
        if topic is None:
            done.refused.append(f"off-subject {entry.id}: unknown id")
            continue
        needed = any(topic.id in links.needs[t.id] for t in topics if t.id not in gone)
        if topic.id in gone:
            why = "the topic is already removed"
        elif topic.id in teaching:
            why = "the editor lists it as teaching a standard part"
        elif topic.id in starter and needed:
            why = "a later topic needs this starter topic"
        elif len(done.off_subject) >= most_off:
            why = f"over the limit of {most_off} off-subject topics"
        else:
            why = refusal(topic.id)
        if why:
            done.refused.append(f"off-subject '{topic.name}': {why}")
            continue
        remove(topic.id, None)
        done.off_subject.append(f"'{topic.name}' ({entry.why.strip()})")

    for topic_id, line in new_line.items():
        if topic_id not in gone:
            by_id[topic_id].line = line
    for area in areas:
        area.topics = [t for t in area.topics if t.id not in gone]
    for topic in planner.topics_of(areas):
        needs = links.needs[topic.id]
        done.lost_links += [f"'{topic.name}' no longer needs '{by_id[n].name}'" for n in needs if n in gone]    # it was off-subject
        topic.needs = [n for n in needs if n not in gone]
    _reorder(areas)

    _add_missing(areas, answer, done, now, next_number, limits, starter_limit)

    present = {t.id for t in planner.topics_of(areas)}
    for entry in answer.covered:
        taught = [now(i) for i in entry.topics if i in by_id]
        done.covered[entry.n] = list(dict.fromkeys(done.covered.get(entry.n, []) + [i for i in taught if i in present]))
    areas[:] = [a for a in areas if a.topics]
    return done


def _add_missing(areas: list[PlanArea], answer: Editor, done: Changes, now, number: int, limits: PlannerLimits,
                 starter_limit: int) -> None:
    names = {planner.name_key(t.name) for t in planner.topics_of(areas)}
    area_by_id = {a.id: a for a in areas}
    behind: dict[tuple[str, str], int] = {}
    for entry in answer.missing:
        name = planner.strip_filler_prefix(entry.name)
        area = area_by_id.get(entry.area)
        key = planner.name_key(name)
        if len(done.added) >= limits.editor_max_missing:
            why = f"over the limit of {limits.editor_max_missing} new topics"
        elif area is None:
            why = f"there is no area {entry.area}"
        elif is_only_filler(name):
            why = "the name says nothing"
        elif key in names:
            why = "the plan already has this name"
        elif area.kind == "starter" and len(area.topics) >= starter_limit:
            why = f"a starter area holds at most {starter_limit} topics"
        else:
            why = None
        if why:
            done.refused.append(f"add '{name}': {why}")
            continue
        anchor = now(entry.after) if entry.after.strip() else ""
        here = [t.id for t in area.topics]
        if anchor == "" or anchor in here:
            at = (here.index(anchor) + 1 if anchor else 0) + behind.get((area.id, anchor), 0)
            behind[area.id, anchor] = behind.get((area.id, anchor), 0) + 1
        else:
            at = len(here)                               # an unknown anchor is skipped: the end of the area
        topic = PlanTopic(id=f"t{number:03d}", name=name, line=entry.line.strip(), type=entry.type,
                          level="foundation" if area.kind == "starter" else entry.level, from_editor=True)
        number += 1
        area.topics.insert(at, topic)
        order = [t.id for t in planner.topics_of(areas)]
        earlier = set(order[:order.index(topic.id)])
        topic.needs = list(dict.fromkeys(n for n in (now(x) for x in entry.needs) if n in earlier))
        names.add(key)
        done.added.append(f"'{name}' in {area.name}")


def nearest_pairs(areas: list[PlanArea], vectors: dict[str, list[float]], *, nearest: int,
                  at_least: float) -> list[tuple[str, str, float]]:
    """Each topic with its closest topics of the same area, the most alike first. Likeness only chooses what to ask: it joins nothing."""
    position = {t.id: n for n, t in enumerate(planner.topics_of(areas))}
    found: dict[tuple[str, str], float] = {}
    for area in areas:
        for topic in area.topics:
            close = sorted(((planner._similarity(vectors[topic.id], vectors[other.id]), other.id) for other in area.topics
                            if other.id != topic.id), key=lambda pair: (-pair[0], position[pair[1]]))
            for similarity, other in close[:nearest]:
                if similarity >= at_least:
                    first, second = sorted((topic.id, other), key=position.__getitem__)
                    found[first, second] = similarity
    return [(a, b, s) for (a, b), s in sorted(found.items(), key=lambda kv: (-kv[1], position[kv[0][0]], position[kv[0][1]]))]


def pairs_block(areas: list[PlanArea], pairs: list[tuple[str, str, float]]) -> str:
    by_id = {t.id: t for t in planner.topics_of(areas)}

    def shown(topic_id: str) -> dict:
        t = by_id[topic_id]
        return {"id": t.id, "name": " ".join(t.name.replace("<", " ").split()), "covers": " ".join(t.line.replace("<", " ").split())}

    rows = "\n".join(json.dumps({"n": n, "first": shown(a), "second": shown(b)}, ensure_ascii=False)
                     for n, (a, b, _) in enumerate(pairs, start=1))
    return f"<pairs>\n{rows}\n</pairs>"


def mark(topic: PlanTopic) -> str:
    return "must" if topic.must_know else "good" if topic.needed_first else "optional"


@dataclass
class Joined:
    """What joining the same lessons did."""

    asked: int = 0
    merges: list[dict] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    into: dict[str, str] = field(default_factory=dict)
    failed: str = ""

    def now(self, topic_id: str) -> str:
        while topic_id in self.into:
            topic_id = self.into[topic_id]
        return topic_id

    def record(self) -> dict:
        return {key: value for key, value in asdict(self).items() if key != "into"}


def _with_extras(line: str, extras: Iterable[str]) -> str:
    new = [e for e in extras if e.lower() not in line.lower()]
    return f"{line.rstrip(' .')}. Also covers: {'; '.join(new)}." if new else line


def merge_same_lessons(areas: list[PlanArea], pairs: list[tuple[str, str, float]], answer: SameLessons, limits: PlannerLimits) -> Joined:
    """Merge the pairs the model calls one lesson. Anything unclear keeps both topics. If A goes into B and B into C, all ends at C."""
    topics = planner.topics_of(areas)
    by_id = {t.id: t for t in topics}
    area_of = {t.id: a for a in areas for t in a.topics}
    links = _Links(topics)
    done = Joined(asked=len(pairs), into=links.into)
    said: dict[int, list] = {}
    for item in answer.pairs:
        said.setdefault(item.n, []).append(item)
    size = {a.id: len(a.topics) for a in areas}
    floor_of = {a.id: _area_floor(a, limits) for a in areas}
    most = _most(limits.editor_repeat_share, len(topics))
    extras: dict[str, list[str]] = {}

    for number, (first, second, similarity) in enumerate(pairs, start=1):
        items = said.get(number, [])
        choices = {item.keep.strip() for item in items}
        label = f"'{by_id[first].name}' and '{by_id[second].name}' (alike {similarity:.3f})"
        if len(choices) != 1:
            done.refused.append(f"{label}: no clear answer")
            continue
        choice = choices.pop()
        if not choice:
            continue
        if choice not in (first, second):
            done.refused.append(f"{label}: the answer names a topic that is not in this pair")
            continue
        dropped = second if choice == first else first
        if dropped in links.into:
            done.refused.append(f"{label}: '{by_id[dropped].name}' is already merged")
            continue
        kept = links.now(choice)
        if kept == dropped:
            continue
        keep, drop, area = by_id[kept], by_id[dropped], area_of[dropped]
        added = [text for item in items if (text := item.add.strip(" .;"))]
        together = list(dict.fromkeys(extras.get(kept, []) + extras.get(dropped, []) + added))
        if similarity < limits.editor_repeat_similarity:
            why = "not alike enough"
        elif planner.numbers_differ(keep.name, drop.name):
            why = "the numbers in the names differ"
        elif len(done.merges) >= most:
            why = f"over the limit of {most} repeats"
        elif size[area.id] <= floor_of[area.id]:
            why = f"the area '{area.name}' must keep {floor_of[area.id]} topics"
        elif len(_with_extras(keep.line, together)) > planner.SUMMARY_CHARS:
            why = "the summary would be too long to keep everything"
        elif not links.merge(kept, dropped):
            why = "the two would then need each other"
        else:
            why = None
        if why:
            done.refused.append(f"{label}: {why}")
            continue
        extras[kept] = together
        extras.pop(dropped, None)
        size[area.id] -= 1
        keep.must_know = keep.must_know or drop.must_know
        keep.needed_first = not keep.must_know and (keep.needed_first or drop.needed_first)
        keep.rank = min((r for r in (keep.rank, drop.rank) if r is not None), default=None)
        done.merges.append({"kept_id": kept, "dropped_id": dropped, "dropped": drop.name, "dropped_line": drop.line})

    old = {topic_id: by_id[topic_id].line for topic_id in extras}
    for topic_id, added in extras.items():
        by_id[topic_id].line = _with_extras(by_id[topic_id].line, added)
    for merge in done.merges:
        final = by_id[done.now(merge["kept_id"])]
        merge |= {"into_id": final.id, "into": final.name, "old_line": old.get(final.id, final.line), "new_line": final.line,
                  "mark": mark(final)}
    for area in areas:
        area.topics = [t for t in area.topics if t.id not in links.into]
        for topic in area.topics:
            topic.needs = links.needs[topic.id]
    areas[:] = [a for a in areas if a.topics]
    _reorder(areas)
    return done


def coverage(headings: dict[int, str], areas: list[PlanArea], covered: dict[int, list[str]], homes: dict[int, str],
             added_by_area: dict[str, list[str]], left_out: set[str]) -> dict:
    """Report which standard parts are covered by the plan."""
    parts, missing, only_left_out = [], [], []
    names = {t.id: t.name for t in planner.topics_of(areas)}
    for number, heading in headings.items():
        ids = covered.get(number, [])
        home = homes.get(number, "")
        parts.append({"n": number, "heading": heading, "area": home, "topics": [names[i] for i in ids if i in names]})
        if not ids:
            missing.append({"n": number, "heading": heading, "area": home, "added_in_area": added_by_area.get(home, [])})
        elif set(ids) <= left_out:
            only_left_out.append(number)
    return {"parts": parts, "missing": missing, "only_left_out": only_left_out}
