"""
core_copy.py - turns a published core into the rows of one stage of a learner's roadmap (pure functions, no model and no network).

Why this file exists:
- Adding a prepared subject to a roadmap costs nothing: every module, concept, link, video and article is already decided. This works out what to
  store; db/core_repo.py stores it.
- When an earlier subject of the same roadmap already teaches a topic (the two cores say so), it is not created a second time: the earlier one
  stays where it is, and what needed the topic now needs that one.

Things a beginner may find surprising:
- A copy takes the core's words with it. Publishing a newer version later changes nothing in a roadmap that already has a copy.
- `steps[...]["segments"]` holds only a marker ("this came from a core"). It tells every job that there is nothing to search for here.
"""
from dataclasses import dataclass

from app.algorithms.core_match import name_key
from app.algorithms.curated_plan import _resources
from app.algorithms.toposort import topological_order
from app.schemas.cores import CoreConcept, CoreFile
from app.schemas.curated import ConceptItem

MARKER_KIND = "core"
NOTE_TITLE = "In short"


@dataclass
class Earlier:
    """A core stage the roadmap already has: the core at the version it was copied from."""
    core: CoreFile
    shared: dict[str, str]                             # topics IT skipped -> the concept slug that stands for them


@dataclass(frozen=True)
class Copy:
    modules: list[dict]                                # slug, title, prepared (in order)
    concepts: list[dict]                               # one per concept created
    edges: list[tuple[str, str, str]]                  # (source slug, target slug, kind); a slug may be one the roadmap already has
    steps: list[dict]                                  # in study order: slug, segments, chosen, gap, built, why_next
    shared: dict[str, str]                             # topic id -> slug of the earlier concept that stands for it


def shared_topics(core: CoreFile, earlier: list[Earlier], present: set[str]) -> dict[str, str]:
    """Which topics of `core` an earlier stage already teaches: {topic id: the slug of its concept}. `present`: the roadmap's concept slugs."""
    out: dict[str, str] = {}
    for stage in earlier:                               # in stage order: the earliest one wins
        other = stage.core.subject
        pairs = [(p.topic, p.their_topic) for p in core.same_as if p.subject == other]
        pairs += [(p.their_topic, p.topic) for p in stage.core.same_as if p.subject == core.subject]
        for mine, theirs in pairs:
            slug = f"{other}.{theirs}" if f"{other}.{theirs}" in present else stage.shared.get(theirs)
            if slug in present:
                out.setdefault(mine, slug)
    return out


def _chosen(core: CoreFile, concept: CoreConcept) -> list[dict]:
    """What the learner is shown: videos (primary first), articles, the note. The same shape as a curated roadmap stores."""
    item = ConceptItem.model_validate(concept.model_dump(exclude={"helps_first"}))
    videos = {youtube_id: video.model_dump() for youtube_id, video in core.videos.items()}
    out = []
    for entry in _resources(item, videos):
        if entry["kind"] == "note":
            entry = {**entry, "title": NOTE_TITLE}
        if entry["kind"] in ("article", "note"):
            entry = {**entry, "source": "prepared"}
        out.append(entry)
    return out


def build_copy(core: CoreFile, *, version: int, shared: dict[str, str], titles_before: dict[str, str]) -> Copy:
    """`titles_before`: {name_key(title): slug} of the concepts the roadmap already has, used to turn "helps to know first" into a real link."""
    subject = core.subject
    kept = [c for c in core.concepts if c.id not in shared]
    ref = {c.id: f"{subject}.{c.id}" for c in core.concepts} | shared
    module_order = {m.id: i for i, m in enumerate(core.modules)}
    used = {c.module for c in kept}
    with_material = {c.module for c in kept if c.resources}
    modules = [{"slug": f"{subject}.{m.id}", "title": m.title, "prepared": m.id in with_material} for m in core.modules if m.id in used]
    marker = [{"kind": MARKER_KIND, "subject": subject, "version": version}]

    concepts, edges, chosen, why = [], {}, {}, {}
    for concept in kept:
        slug = ref[concept.id]
        relates_to, missing = concept.relates_to, []
        for before in concept.prerequisites:
            edges[(ref[before], slug, "prerequisite")] = None
        for title in concept.helps_first:
            known = titles_before.get(name_key(title))
            if known:
                edges[(known, slug, "prerequisite")] = None
            else:
                missing.append(title)
        if missing:
            relates_to = f"{relates_to} Helps to know first: {'; '.join(missing)}."
        for related in concept.related:
            if ref[related.concept] != slug:
                edges[(slug, ref[related.concept], related.kind)] = None
        data = concept.model_dump(mode="json")
        concepts.append({
            "slug": slug, "module": f"{subject}.{concept.module}", "title": concept.title, "level": concept.level,
            "description": concept.description, "why_it_matters": concept.why_it_matters, "relates_to": relates_to,
            "key_terms": list(concept.key_terms), "questions": data["questions"], "est_minutes": concept.est_minutes,
            "weight": concept.weight, "priority": concept.priority, "interview_first": concept.interview_first, "rank": concept.rank,
            "practice": data["practice"],
        })
        chosen[slug] = (concept.module, _chosen(core, concept) if concept.module in with_material else [])
        why[slug] = concept.why_next or ""

    file_order = {f"{subject}.{c.id}": (module_order[c.module], i) for i, c in enumerate(kept)}
    inside = [(s, t) for s, t, kind in edges if kind == "prerequisite" and s in file_order and t in file_order]
    steps = []
    for slug in topological_order(list(file_order), inside, priority=file_order.__getitem__):
        module, items = chosen[slug]
        prepared = module in with_material
        steps.append({"slug": slug, "segments": marker if prepared else [], "chosen": items, "built": prepared, "why_next": why[slug],
                      "gap": prepared and not any(i["kind"] == "curated_video" for i in items)})
    return Copy(modules=modules, concepts=concepts, edges=list(edges), steps=steps, shared=dict(shared))
