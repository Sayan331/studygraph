"""
core_make.py - builds a core file from the author's curated file, or from a plan made from a blank form (pure functions).

Why this file exists:
- A core can start in two places only. Neither reads a roadmap from the database, so nothing a learner typed, uploaded or received can end up in
  a core: the inputs are a file in the private folder, or a plan made just now from the subject's name alone.
- Cutting a subject out of a larger roadmap means changing words. Every change is recorded, before and after, so the owner can read them all.

Things a beginner may find surprising:
- A topic that needed a topic of ANOTHER subject cannot keep that link (the other topic is not in the core). Its title moves to `helps_first`.
- Text the planner wrote may be longer than a core allows; it is cut at a word, never in the middle of one.
"""
from dataclasses import dataclass

from app.schemas.cores import FORMAT, Recipe

REWRITABLE = ("title", "description", "why_it_matters", "relates_to", "why_next", "note")


@dataclass(frozen=True)
class Change:
    where: str                 # a topic id, or "the core"
    field: str
    before: str
    after: str
    reason: str = ""


class MakeRefused(Exception):
    """The core cannot be built from this recipe; the message says why."""


def _origin(recipe: Recipe, kind: str, today: str, planner: str = "", models: list[str] | None = None) -> dict:
    return {"kind": kind, "record": recipe.record, "made_on": today, "planner": planner, "models": models or []}


def _header(recipe: Recipe) -> dict:
    return {"format": FORMAT, "subject": recipe.subject, "title": recipe.title, "accepted_names": recipe.accepted_names,
            "covers": recipe.covers, "not_covered": recipe.not_covered, "stability": recipe.stability,
            "same_as": [p.model_dump() for p in recipe.same_as], "kept_apart": [p.model_dump() for p in recipe.kept_apart]}


def video_ids(data: dict, recipe: Recipe) -> list[str]:
    """The videos the chosen modules use (their title, channel and length must be asked from YouTube)."""
    wanted = set(recipe.modules)
    return list(dict.fromkeys(r["youtube_id"] for c in data["concepts"] if c["module"] in wanted
                              for r in c.get("resources", []) if r["type"] == "video"))


def from_curated(data: dict, recipe: Recipe, videos: dict[str, dict], today: str) -> tuple[dict, list[Change]]:
    """`data`: a curated roadmap file. `videos`: {id: {"title", "channel", "duration_s"}}. Returns (the core file, every change made)."""
    modules = {m["id"]: m for m in data["modules"]}
    if not recipe.modules or (unknown := [m for m in recipe.modules if m not in modules]):
        raise MakeRefused(f"The recipe must name modules of the file. Unknown or none: {unknown if recipe.modules else 'none named'}.")
    chosen = [m for m in data["modules"] if m["id"] in set(recipe.modules)]
    concepts = [c for c in data["concepts"] if c["module"] in set(recipe.modules)]
    inside = {c["id"] for c in concepts}
    titles = {c["id"]: c["title"] for c in data["concepts"]}
    for name, ids in (("priority", recipe.priority), ("rewrite", recipe.rewrite), ("reasons", recipe.reasons)):
        if unknown := sorted(set(ids) - inside - {"the core"}):
            raise MakeRefused(f"'{name}' names topics that are not in the chosen modules: {unknown}.")
    if missing := sorted({r["youtube_id"] for c in concepts for r in c.get("resources", []) if r["type"] == "video"} - set(videos)):
        raise MakeRefused(f"YouTube gave nothing for these videos (deleted or private?): {missing}.")

    changes: list[Change] = []
    out = []
    for source in concepts:
        concept = {key: value for key, value in source.items()}
        cid = concept["id"]
        reason = recipe.reasons.get(cid, "")
        for name, text in recipe.rewrite.get(cid, {}).items():
            if name not in REWRITABLE:
                raise MakeRefused(f"'{cid}': the field '{name}' cannot be rewritten (only {', '.join(REWRITABLE)}).")
            changes.append(Change(cid, name, concept.get(name) or "", text, reason))
            concept[name] = text
        priority = recipe.priority.get(cid, concept.get("priority") or "good")
        if priority != concept.get("priority"):
            changes.append(Change(cid, "priority", concept.get("priority") or "", priority, reason))
        concept["priority"] = priority
        outside = [p for p in concept.get("prerequisites", []) if p not in inside]
        concept["prerequisites"] = [p for p in concept.get("prerequisites", []) if p in inside]
        concept["helps_first"] = [titles.get(p, p) for p in outside]
        if outside:
            changes.append(Change(cid, "needs first (another subject)", "; ".join(titles.get(p, p) for p in outside),
                                  f"Helps to know first: {'; '.join(concept['helps_first'])}.", "that topic is not part of this subject"))
        dropped = [r["concept"] for r in concept.get("related", []) if r["concept"] not in inside]
        concept["related"] = [r for r in concept.get("related", []) if r["concept"] in inside]
        if dropped:
            changes.append(Change(cid, "related topics (another subject)", "; ".join(titles.get(p, p) for p in dropped), "(link removed)",
                                  "that topic is not part of this subject"))
        out.append(concept)

    stages = {s["id"]: s for s in data["stages"]}
    stage_ids = list(dict.fromkeys(m["stage"] for m in chosen))
    stage = stages[stage_ids[0]]
    outcome = recipe.outcome or stage["outcome"]
    if outcome != stage["outcome"]:
        changes.append(Change("the core", "outcome", stage["outcome"], outcome))
    if stage.get("title") != recipe.title:
        changes.append(Change("the core", "title", stage.get("title", ""), recipe.title, "the stage's title described the roadmap's stage"))
    used = {r["youtube_id"] for c in out for r in c.get("resources", []) if r["type"] == "video"}
    core = {**_header(recipe), "origin": _origin(recipe, "curated_file", today), "outcome": outcome, "project": stage.get("project"),
            "modules": [{"id": m["id"], "title": m["title"]} for m in chosen], "concepts": out,
            "videos": {i: videos[i] for i in videos if i in used}}
    return core, changes


def clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def from_plan(recipe: Recipe, graph, order: list[str], priorities: dict[str, str], *, today: str, models: list[str]) -> dict:
    """A core from a plan made from a blank form. `graph`: the planner's concept graph; `priorities`: {slug: "must"|"good"|"optional"}.
    It has no videos or articles yet: those are chosen by a person before publishing, or searched when the learner prepares a module."""
    position = {slug: i for i, slug in enumerate(order)}
    before: dict[str, list[str]] = {}
    related: dict[str, list[dict]] = {}
    for edge in graph.edges:
        if edge.kind == "prerequisite":
            before.setdefault(edge.target, []).append(edge.source)
        else:
            related.setdefault(edge.source, []).append({"concept": edge.target, "kind": edge.kind})
    concepts = []
    for concept in sorted(graph.concepts, key=lambda c: position[c.slug]):
        concepts.append({
            "id": concept.slug, "module": concept.module, "title": clip(concept.title, 120), "level": concept.level,
            "description": clip(concept.description, 1000), "why_it_matters": clip(concept.why_it_matters, 600),
            "relates_to": clip(concept.relates_to_summary, 600), "key_terms": [clip(t, 80) for t in concept.key_terms[:10]],
            "questions": [{"question": clip(q.question, 400), "follow_ups": [clip(f, 400) for f in q.follow_ups[:3]],
                           "strong_answer_includes": [clip(s, 300) for s in q.strong_answer_includes[:5]]}
                          for q in concept.interview_questions[:4]],
            "est_minutes": concept.est_minutes, "weight": concept.market_weight, "priority": priorities.get(concept.slug, "good"),
            "prerequisites": before.get(concept.slug, []), "related": related.get(concept.slug, []), "resources": [], "practice": [],
            "helps_first": []})
    outcome = recipe.outcome or f"You can explain the main ideas of {recipe.title} and answer questions about them."
    return {**_header(recipe), "origin": _origin(recipe, "blank_form", today, recipe.planner, models), "outcome": outcome, "project": None,
            "modules": [{"id": m.slug, "title": clip(m.title, 120)} for m in graph.modules], "concepts": concepts, "videos": {}}


def changes_markdown(title: str, changes: list[Change]) -> str:
    """Every changed text, before and after, for the owner to read."""
    out = [f"# {title}: every change made when this core was cut from the curated file", "",
           f"{len(changes)} changes. Everything not listed here is word for word as in the file.", ""]
    for where in dict.fromkeys(c.where for c in changes):
        out.append(f"## {where}")
        for change in (c for c in changes if c.where == where):
            out += ["", f"**{change.field}**" + (f" - {change.reason}" if change.reason else ""),
                    f"- before: {change.before or '(nothing)'}", f"- after: {change.after}"]
        out.append("")
    return "\n".join(out)
