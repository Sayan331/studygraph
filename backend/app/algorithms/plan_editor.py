"""
plan_editor.py - applies the final editor's list of changes to a plan, inside limits set by code (pure functions: no model, no network).

Why this file exists: the final editor is one model answer that can remove, add and unlink topics. A mediocre or confused answer must not be
able to wreck a plan, so nothing it says is applied as it stands. Every change is checked here: unknown ids are skipped, removals are
capped (for the whole plan and for each area), two topics count as a repeat only if their meaning vectors are close, and prerequisites
still point only backwards, so no circle can appear. What is refused is returned with its reason, for the log and the check report.

Also here: the two blocks of text the editor reads, and the list of which standard parts of the subject ended up taught.

Order of the changes: wrong prerequisites, repeats, off-subject topics, missing topics. All ids are the ones the editor was shown.

A beginner may be surprised that "at most 35%" is counted on the plan as the editor saw it, not on what is left after earlier removals.
"""
from dataclasses import asdict, dataclass, field
from math import ceil, floor

from app.algorithms import planner
from app.limits import PlannerLimits
from app.schemas.planner import Editor, PlanArea, PlanTopic, is_only_filler


def headings_block(headings: dict[int, str]) -> str:
    rows = "\n".join(f"{n}. {text}" for n, text in headings.items())
    return f"<headings>\n{rows}\n</headings>"


def plan_block(areas: list[PlanArea]) -> str:
    """Every area with its id, kind and name, and below it its topics in study order, as the editor's prompt describes."""
    rows: list[str] = []
    for area in areas:
        rows.append(f"{area.id} | {area.kind} | {area.name}")
        rows += [f"{t.id} | {t.level} | needs: {', '.join(t.needs) or '-'} | {t.name}: {t.line}" for t in area.topics]
    return "<plan>\n" + "\n".join(rows) + "\n</plan>"


@dataclass
class Changes:
    """What was done with the editor's answer. Plain sentences, because a person reads them."""

    repeats: list[str] = field(default_factory=list)
    off_subject: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    unlinked: list[str] = field(default_factory=list)          # wrong prerequisites removed
    lost_links: list[str] = field(default_factory=list)        # prerequisites that went with a removed topic
    refused: list[str] = field(default_factory=list)
    covered: dict[int, list[str]] = field(default_factory=dict)     # heading number -> ids of the topics that teach it afterwards

    def record(self) -> dict:
        return {key: value for key, value in asdict(self).items() if key != "covered"}


def _most(share: float, total: int) -> int:
    return floor(share * total + 1e-9)


def apply_editor(areas: list[PlanArea], answer: Editor, vectors: dict[str, list[float]], limits: PlannerLimits, *,
                 starter_limit: int) -> Changes:
    """Change `areas` in place. `vectors` = meaning vector of every topic id; `starter_limit` = most topics a starter area may hold."""
    done = Changes()
    topics = planner.topics_of(areas)
    by_id = {t.id: t for t in topics}
    position = {t.id: n for n, t in enumerate(topics)}
    area_of = {t.id: a for a in areas for t in a.topics}
    total = len(topics)
    next_number = 1 + max((int(t.id[1:]) for t in topics), default=0)

    # ---------- wrong prerequisites ----------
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

    # ---------- what may still be removed ----------
    size = {a.id: len(a.topics) for a in areas}
    floor_of = {a.id: 0 if a.kind == "starter" else max(ceil(limits.editor_area_keep_share * len(a.topics) - 1e-9),
                                                        min(limits.editor_area_keep_topics, len(a.topics))) for a in areas}
    most_removed = _most(limits.editor_removed_share, total)
    gone: dict[str, str | None] = {}                     # removed id -> the id that now teaches it, or None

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

    # ---------- repeats, the most alike first ----------
    known = []
    for entry in answer.repeats:
        if entry.keep in by_id and entry.drop in by_id and entry.keep != entry.drop:
            known.append(entry)
        else:
            done.refused.append(f"repeat keep {entry.keep} drop {entry.drop}: unknown or equal ids")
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
        if why:
            done.refused.append(f"repeat {label}: {why}")
            continue
        remove(drop.id, keep.id)
        done.repeats.append(label)
        line = entry.line.strip()
        if len(line) >= 10 and len(line) > len(new_line.get(keep.id, "")):
            new_line[keep.id] = line

    def now(topic_id: str) -> str | None:
        """The id that teaches what this one taught, after the removals so far."""
        while topic_id in gone:
            topic_id = gone[topic_id]
            if topic_id is None:
                return None
        return topic_id

    # ---------- off-subject topics ----------
    teaching = {now(i) for c in answer.covered for i in c.topics if i in by_id} - {None}
    most_off = _most(limits.editor_off_subject_share, total)
    starter = planner.starter_ids(areas)
    for entry in answer.off_subject:
        topic = by_id.get(entry.id)
        if topic is None:
            done.refused.append(f"off-subject {entry.id}: unknown id")
            continue
        needed = any(now(n) == topic.id for t in topics if t.id not in gone and position[t.id] > position[topic.id] for n in t.needs)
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

    # ---------- apply the removals ----------
    for topic_id, line in new_line.items():
        if topic_id not in gone:
            by_id[topic_id].line = line
    for area in areas:
        area.topics = [t for t in area.topics if t.id not in gone]
    for topic in planner.topics_of(areas):
        needs = []
        for need in topic.needs:
            other = now(need)
            if other is not None and position[other] < position[topic.id]:      # only backwards, so there can be no circle
                needs.append(other)
            else:
                done.lost_links.append(f"'{topic.name}' no longer needs '{by_id[need].name}'")
        topic.needs = list(dict.fromkeys(needs))

    _add_missing(areas, answer, done, now, next_number, limits, starter_limit)

    present = {t.id for t in planner.topics_of(areas)}
    for entry in answer.covered:
        taught = [now(i) for i in entry.topics if i in by_id]
        done.covered[entry.n] = list(dict.fromkeys(done.covered.get(entry.n, []) + [i for i in taught if i in present]))
    areas[:] = [a for a in areas if a.topics]
    return done


def _add_missing(areas: list[PlanArea], answer: Editor, done: Changes, now, number: int, limits: PlannerLimits,
                 starter_limit: int) -> None:
    """Add the standard topics the editor found nobody had written."""
    names = {planner.name_key(t.name) for t in planner.topics_of(areas)}
    area_by_id = {a.id: a for a in areas}
    behind: dict[tuple[str, str], int] = {}              # (area, anchor) -> how many were put there, to keep the editor's order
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


def coverage(headings: dict[int, str], areas: list[PlanArea], covered: dict[int, list[str]], homes: dict[int, str],
             added_by_area: dict[str, list[str]], left_out: set[str]) -> dict:
    """Every standard part of the subject with its area and the topics that teach it, and the parts that nobody teaches.

    `homes` = heading number -> area name. A part the editor named no topic for is reported as missing, even if the editor added topics to
    its area: nothing says that one of them teaches it, so the names are listed for a person to judge."""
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
