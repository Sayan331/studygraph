"""Apply roadmap rules across multiple subject stages."""
import re
from collections.abc import Iterable, Sequence
from datetime import date

from app.algorithms import planner
from app.algorithms.subjects import Source, deadline_days
from app.schemas.graph import ConceptOutline, Edge
from app.schemas.profile import Intake, LearnerProfile, ProfilerAnswer
from app.schemas.subjects import PlanForm

SLUG_MAX = 30
LEVEL_ANSWER = {"none": "I have not studied it yet.", "beginner": "Beginner: I know the basics.",
                "intermediate": "Intermediate: I have used it.", "advanced": "Advanced: I know it well."}
UNFINISHED = ("waiting", "planning", "paused", "failed")


def stage_slug(name: str, taken: Iterable[str]) -> str:
    """Build the stable slug for a roadmap stage."""
    used = set(taken)
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:SLUG_MAX].strip("-") or "subject"
    slug, n = base, 2
    while slug in used:
        slug = f"{base[:SLUG_MAX - len(str(n)) - 1].rstrip('-')}-{n}"
        n += 1
    return slug


def _level_answer(subject: str, level: str) -> ProfilerAnswer:
    return ProfilerAnswer(question=f"What is your level in {subject}?"[:300], answer=LEVEL_ANSWER[level])


def roadmap_intake(form: PlanForm, subjects: Sequence[tuple[str, str | None]], today: date) -> Intake:
    """Build the intake shared by all roadmap stages."""
    return Intake(topics=[name[:100] for name, _ in subjects][:5], goal=form.goal, target_role=form.target_role[:100],
                  background=form.background[:1000], weekly_hours=form.weekly_hours, deadline_days=deadline_days(form, today),
                  known_topics=form.known_topics[:30], answers=[_level_answer(n, lv) for n, lv in subjects if lv][:4])


def stage_intake(intake: Intake, subject: str, level: str | None) -> Intake:
    return intake.model_copy(update={"topics": [subject], "answers": [_level_answer(subject, level)] if level else []})


def stage_profile(profile: LearnerProfile, subject: str, others: Sequence[str]) -> LearnerProfile:
    """Keep only profile levels relevant to one stage."""
    mine = [x for x in profile.levels
            if planner.is_subject_itself(x.domain, [subject]) or not planner.is_subject_itself(x.domain, list(others))]
    return profile.model_copy(update={"levels": mine})


def topic_priorities(order: Sequence[str], weight: dict[str, float], must_share: float) -> dict[str, str]:
    place = {slug: i for i, slug in enumerate(order)}
    heaviest = set(sorted(order, key=lambda slug: (-weight[slug], place[slug]))[:int(must_share * len(order))])
    return {slug: "must" if slug in heaviest else "good" for slug in order}


def close_pairs(new: Sequence[tuple[str, str]], old: Sequence[tuple[str, str]], new_vectors: Sequence[Sequence[float]],
                old_vectors: Sequence[Sequence[float]], at: float) -> list[tuple[str, str]]:
    pairs = []
    for (key, title), vector in zip(new, new_vectors, strict=True):
        best = max(((sum(a * b for a, b in zip(vector, other)), i) for i, other in enumerate(old_vectors)), default=(0.0, -1))
        if best[1] >= 0 and best[0] >= at and not planner.numbers_differ(title, old[best[1]][1]):
            pairs.append((key, old[best[1]][0]))
    return pairs


def without_shared(outline: ConceptOutline, shared: dict[str, str]) -> tuple[ConceptOutline, list[tuple[str, str]]]:
    concepts = [c for c in outline.concepts if c.slug not in shared]
    kept = {c.slug for c in concepts}
    used = {c.module for c in concepts}
    edges, links = [], []
    for edge in outline.edges:
        if edge.source in kept and edge.target in kept:
            edges.append(edge)
        elif edge.source in shared and edge.target in kept and edge.kind == "prerequisite":
            links.append((shared[edge.source], edge.target))
    # model_copy, not a new model: the outline was checked when it was made, and removing topics must not fail its size rules
    out = outline.model_copy(update={"modules": [m for m in outline.modules if m.slug in used], "concepts": concepts,
                                     "edges": [Edge(source=e.source, target=e.target, kind=e.kind) for e in edges]})
    return out, sorted(set(links))


def order_stages(slugs: Sequence[str], needs: dict[str, set[str]]) -> list[str]:
    """Order stages after the stages they depend on."""
    left, done = list(slugs), []
    while left:
        ready = next((s for s in left if not (needs.get(s, set()) - {s}) & set(left)), left[0])
        left.remove(ready)
        done.append(ready)
    return done


def shown_state(stored: str, job_running: bool) -> str:
    """Return the learner-facing state of a stage."""
    return "paused" if stored == "planning" and not job_running else stored


def to_sources(stored: list[dict]) -> list[Source]:
    return [Source(t["reason_from"], t["text"], t.get("project", "")) for t in stored]
