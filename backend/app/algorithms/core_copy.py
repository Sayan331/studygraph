"""Build a roadmap stage from a prepared core."""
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
    core: CoreFile
    shared: dict[str, str]


@dataclass(frozen=True)
class Copy:
    modules: list[dict]
    concepts: list[dict]
    edges: list[tuple[str, str, str]]
    steps: list[dict]
    shared: dict[str, str]


def shared_topics(core: CoreFile, earlier: list[Earlier], present: set[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for stage in earlier:
        other = stage.core.subject
        pairs = [(p.topic, p.their_topic) for p in core.same_as if p.subject == other]
        pairs += [(p.their_topic, p.topic) for p in stage.core.same_as if p.subject == core.subject]
        for mine, theirs in pairs:
            slug = f"{other}.{theirs}" if f"{other}.{theirs}" in present else stage.shared.get(theirs)
            if slug in present:
                out.setdefault(mine, slug)
    return out


def _chosen(core: CoreFile, concept: CoreConcept) -> list[dict]:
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
