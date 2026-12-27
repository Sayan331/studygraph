"""
stages.py - the rules for a roadmap made of several subjects, one stage each (pure functions: no model, no database, no network).

Why this file exists:
- Each subject is planned by itself. Code, not a model, decides what follows from that: the stage's name in the database, what the planner is
  told about the learner, which topics an earlier stage already teaches, what is removed for it, and the order of the stages.

Things a beginner may find surprising:
- A topic is "the same" only if two tests agree: the titles are very close (a free local embedding model) AND the light model says so. Here is
  only the first test and what to do with the answer. A repeat is better than a lost topic.
- Stages keep the order the learner saw, except where one stage needs a topic that another one teaches: that one moves earlier.
"""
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
    """A short name for one stage, unique in its roadmap: "Operating Systems" -> "operating-systems". It is also the first part of the slug of
    every module and concept of the stage, so it has no dot."""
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
    """The form as one intake for the whole roadmap: what the learner profile and the market analysis are made from. An intake holds 5 topics and
    4 answers, so only the first ones are named; each stage gets its own subject and level later (`stage_intake`).
    The job description is NOT part of it."""
    return Intake(topics=[name[:100] for name, _ in subjects][:5], goal=form.goal, target_role=form.target_role[:100],
                  background=form.background[:1000], weekly_hours=form.weekly_hours, deadline_days=deadline_days(form, today),
                  known_topics=form.known_topics[:30], answers=[_level_answer(n, lv) for n, lv in subjects if lv][:4])


def stage_intake(intake: Intake, subject: str, level: str | None) -> Intake:
    """What the planner of one stage is given."""
    return intake.model_copy(update={"topics": [subject], "answers": [_level_answer(subject, level)] if level else []})


def stage_profile(profile: LearnerProfile, subject: str, others: Sequence[str]) -> LearnerProfile:
    """The learner profile without the levels that are about OTHER subjects of this roadmap: "System Design: none" says nothing about what comes
    before Databases, and the planner would otherwise add refresher topics for it."""
    mine = [x for x in profile.levels
            if planner.is_subject_itself(x.domain, [subject]) or not planner.is_subject_itself(x.domain, list(others))]
    return profile.model_copy(update={"levels": mine})


def topic_priorities(order: Sequence[str], weight: dict[str, float], must_share: float) -> dict[str, str]:
    """For the planner that has no must-know of its own: the heaviest share is "must"; the others are "good"."""
    place = {slug: i for i, slug in enumerate(order)}
    heaviest = set(sorted(order, key=lambda slug: (-weight[slug], place[slug]))[:int(must_share * len(order))])
    return {slug: "must" if slug in heaviest else "good" for slug in order}


def close_pairs(new: Sequence[tuple[str, str]], old: Sequence[tuple[str, str]], new_vectors: Sequence[Sequence[float]],
                old_vectors: Sequence[Sequence[float]], at: float) -> list[tuple[str, str]]:
    """(new key, old key) for every new topic that looks like one an earlier stage teaches: its closest old title, at least `at` alike (vectors of
    length 1, so the dot product is the cosine), and not told apart by a number ("Layer 4" against "Layer 7"). `new`/`old` are (key, title)."""
    pairs = []
    for (key, title), vector in zip(new, new_vectors, strict=True):
        best = max(((sum(a * b for a, b in zip(vector, other)), i) for i, other in enumerate(old_vectors)), default=(0.0, -1))
        if best[1] >= 0 and best[0] >= at and not planner.numbers_differ(title, old[best[1]][1]):
            pairs.append((key, old[best[1]][0]))
    return pairs


def without_shared(outline: ConceptOutline, shared: dict[str, str]) -> tuple[ConceptOutline, list[tuple[str, str]]]:
    """Take out the topics an earlier stage already teaches. Returns (the outline without them and without emptied modules, [(earlier concept,
    topic of this stage)] that now needs it). What the earlier topic itself needs is left as it is."""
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
    """The stages in list order, except that a stage comes after the stages it needs a topic from. If two need each other, list order decides."""
    left, done = list(slugs), []
    while left:
        ready = next((s for s in left if not (needs.get(s, set()) - {s}) & set(left)), left[0])
        left.remove(ready)
        done.append(ready)
    return done


def shown_state(stored: str, job_running: bool) -> str:
    """"planning" with no job running means the job was interrupted: it shows as paused, with a "Continue" button."""
    return "paused" if stored == "planning" and not job_running else stored


def to_sources(stored: list[dict]) -> list[Source]:
    """The texts kept for the personal part (roadmaps.analysis["texts"]) as the form's sources again."""
    return [Source(t["reason_from"], t["text"], t.get("project", "")) for t in stored]
