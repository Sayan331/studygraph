"""
curated_plan.py - turns a checked roadmap file into the rows to store, and says what an import would change (pure functions).

Why this file exists:
- The importer must show what would be added, changed or hidden BEFORE it writes. Comparing the rows built from the last imported file with the rows
  built from the new one answers that without reading the text back from the database: nothing but the importer can edit a curated roadmap, so the
  last imported file is what is stored.
- A concept is recognised by its id. Its database row (and so everyone's ticks) stays when its title, module or anything else changes.
- Code computes the study order: prerequisites first, then module, level, rank and weight.

No network and no database here. The data must already have passed the checks in curated_check.py.
"""
from collections.abc import Collection
from dataclasses import dataclass, field
from urllib.parse import urlparse

from app.algorithms.toposort import topological_order
from app.schemas.curated import ArticleResource, ConceptItem, VideoResource

NOTE_TITLE = "Written for this roadmap"
_LEVELS = {"foundation": 0, "core": 1, "advanced": 2}
_NO_RANK = 10**9                                      # an unranked concept comes after the ranked ones of its module and level


@dataclass(frozen=True)
class Desired:
    """What the database should hold for one curated roadmap."""
    title: str
    topics: list[str]
    plan: dict                                        # label, stages, author_hours, sources, sources_note
    modules: list[dict]                               # slug, title, stage, position
    concepts: list[dict]                              # one per concept, keyed by "slug"
    edges: list[tuple[str, str, str]]                 # (source slug, target slug, kind)
    order: list[str]                                  # concept slugs in study order


@dataclass
class Changes:
    added: list[str] = field(default_factory=list)
    changed: dict[str, list[str]] = field(default_factory=dict)      # slug -> names of the fields that differ
    hidden: list[str] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)
    modules_added: list[str] = field(default_factory=list)
    modules_changed: list[str] = field(default_factory=list)
    modules_hidden: list[str] = field(default_factory=list)
    roadmap: list[str] = field(default_factory=list)                 # title, topics, stages, label, ...
    order_changed: bool = False

    @property
    def empty(self) -> bool:
        return self == Changes()


def _resources(item: ConceptItem, videos: dict[str, dict]) -> list[dict]:
    """What the learner is shown, in order: the videos (primary first), the articles, the note. The video's title, channel and length are what
    YouTube said, and they are saved here, with the concept, so that nothing is written to the table of videos that other roadmaps search."""
    parsed = [VideoResource.model_validate(r) for r in item.resources if r["type"] == "video"]
    out = []
    for video in sorted(parsed, key=lambda v: v.role != "primary"):
        known = videos[video.youtube_id]
        timed = video.start_s is not None and video.end_s is not None
        out.append({"kind": "curated_video", "youtube_id": video.youtube_id, "title": known["title"], "channel": known["channel"],
                    "duration_s": known["duration_s"], "role": video.role, "start_s": video.start_s if timed else 0,
                    "end_s": video.end_s if timed else known["duration_s"], "whole": not timed, "depth": video.depth, "summary": video.summary,
                    "timestamps_checked": video.timestamps_checked})
    for article in (ArticleResource.model_validate(r) for r in item.resources if r["type"] == "article"):
        out.append({"kind": "article", "title": article.title, "url": article.url,
                    "domain": (urlparse(article.url).hostname or "").removeprefix("www."), "section": article.section,
                    "summary": article.summary, "source": "curated"})
    if item.note:
        out.append({"kind": "note", "title": NOTE_TITLE, "summary": item.note, "source": "curated"})
    return out


def build_desired(data: dict, videos: dict[str, dict]) -> Desired:
    """`videos` maps a YouTube id to {"title", "channel", "duration_s"}."""
    items = [ConceptItem.model_validate(c) for c in data["concepts"]]
    known = {c.id for c in items}
    modules = [{"slug": m["id"].strip(), "title": m["title"].strip(), "stage": m["stage"].strip(), "position": i}
               for i, m in enumerate(data["modules"], 1)]
    position = {m["slug"]: m["position"] for m in modules}

    concepts, edges = [], {}
    for item in items:
        concepts.append({
            "slug": item.id, "module": item.module, "title": item.title, "level": item.level, "description": item.description,
            "why_it_matters": item.why_it_matters, "relates_to": item.relates_to, "key_terms": list(item.key_terms),
            "questions": [q.model_dump() for q in item.questions], "est_minutes": item.est_minutes, "weight": item.weight,
            "priority": item.priority, "interview_first": item.interview_first, "rank": item.rank, "practice": item.practice,
            "why_next": item.why_next or "", "resources": _resources(item, videos),
        })
        # A prerequisite from a stage that is not in these files has no edge yet; it gets one when that stage is imported with them.
        for before in item.prerequisites:
            if before in known:
                edges[(before, item.id, "prerequisite")] = None
        for related in item.related:
            if related.concept in known:
                edges[(item.id, related.concept, related.kind)] = None

    by_slug = {c["slug"]: (position[c["module"]], _LEVELS[c["level"]], c["rank"] or _NO_RANK, -c["weight"], i)
               for i, c in enumerate(concepts)}
    order = topological_order(list(by_slug), [(s, t) for s, t, kind in edges if kind == "prerequisite"], priority=by_slug.__getitem__)

    plan = {"label": data.get("label"), "author_hours": data.get("author_hours"), "sources": data.get("sources", []),
            "sources_note": data.get("sources_note"),
            "stages": [{"id": s["id"], "title": s["title"], "outcome": s["outcome"], "project": s.get("project"),
                        "author_hours": s.get("author_hours")} for s in data["stages"]]}
    return Desired(title=data["title"].strip(), topics=[t.strip() for t in data["topics"]], plan=plan, modules=modules, concepts=concepts,
                   edges=list(edges), order=order)


def _links(desired: Desired) -> dict[str, dict[str, set]]:
    """Per concept: what it needs, and what it is related to."""
    out: dict[str, dict[str, set]] = {c["slug"]: {"prerequisites": set(), "related": set()} for c in desired.concepts}
    for source, target, kind in desired.edges:
        if kind == "prerequisite":
            out[target]["prerequisites"].add(source)
        else:
            out[source]["related"].add((target, kind))
    return out


def compare(old: Desired | None, new: Desired, visible: Collection[str], removed: Collection[str], modules: Collection[str]) -> Changes:
    """What writing `new` would do. `old` = the last imported file's rows (None before the first import). `visible` and `removed` are the slugs
    of the concepts stored now, shown and hidden; `modules` are the slugs of the modules that have a shown concept."""
    changes = Changes()
    new_concepts = {c["slug"]: c for c in new.concepts}
    changes.added = [s for s in new_concepts if s not in visible and s not in removed]
    changes.restored = [s for s in new_concepts if s in removed]
    changes.hidden = sorted(s for s in visible if s not in new_concepts)
    changes.modules_added = [m["slug"] for m in new.modules if m["slug"] not in modules]
    changes.modules_hidden = sorted(set(modules) - {m["slug"] for m in new.modules})
    if old is None:
        return changes

    old_concepts = {c["slug"]: c for c in old.concepts}
    old_links, new_links = _links(old), _links(new)
    for slug, concept in new_concepts.items():
        before = old_concepts.get(slug)                # None: new, or hidden since an earlier file; either way it is listed above
        if before is None:
            continue
        names = [key for key in concept if key != "slug" and concept[key] != before[key]]
        names += [key for key in ("prerequisites", "related") if old_links[slug][key] != new_links[slug][key]]
        if names:
            changes.changed[slug] = names

    old_modules = {m["slug"]: m for m in old.modules}
    changes.modules_changed = [m["slug"] for m in new.modules if m["slug"] in old_modules and m["slug"] in modules
                               and (m["title"], m["stage"]) != (old_modules[m["slug"]]["title"], old_modules[m["slug"]]["stage"])]
    changes.roadmap = [name for name, a, b in [("title", old.title, new.title), ("topics", old.topics, new.topics),
                                               *((key, old.plan.get(key), new.plan[key]) for key in new.plan)] if a != b]
    changes.order_changed = [s for s in old.order if s in new_concepts] != [s for s in new.order if s in old_concepts]
    return changes
