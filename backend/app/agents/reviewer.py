"""Review an entire learning path."""
from dataclasses import dataclass, field

from app.agents.educator import cut_at_word
from app.llm.gateway import reviewer_tier_for
from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.path import PathView
from app.schemas.profile import LearnerProfile
from app.schemas.review import ReviewIssue, ReviewReport

MAX_ISSUES = 12


@dataclass
class ReviewResult:
    verdict: str = ""
    issues: list[ReviewIssue] = field(default_factory=list)
    model: str = ""


def build_review_message(profile: LearnerProfile | None, topics: list[str], path: PathView) -> str:
    if profile is None:
        learner = "No profile is available."
    else:
        levels = "; ".join(f"{d.domain}: {d.level}" for d in profile.levels)
        learner = f"Levels: {levels}\nKnows already: {', '.join(profile.known_concepts) or 'nothing stated'}\nTarget depth: {profile.target_depth}"
    modules: dict[str, list[str]] = {}
    for step in path.steps:
        head = f'<step n="{step.position}" slug="{step.concept_slug}" level="{step.level}" minutes="{step.est_minutes or "?"}"'
        head += f' fallback="{step.fallback[0].kind}">' if step.fallback else ">"
        if not step.segments:
            body = "<gap/>"
        else:
            body = "\n".join(f'<segment minutes="{round((s.end_s - s.start_s) / 60, 1)}" score="{s.score}" depth="{s.depth}">{s.summary or "(none)"}</segment>'
                             for s in step.segments)
        modules.setdefault(str(step.module_id), []).append(f"{head}\nConcept: {step.concept_title}\n{body}\n</step>")
    blocks = "\n".join(f'<module n="{n}">\n' + "\n".join(steps) + "\n</module>" for n, steps in enumerate(modules.values(), start=1))
    return f"<learner>\n{learner}\n</learner>\n<topics>\n{', '.join(topics)}\n</topics>\n<modules>\n{blocks}\n</modules>"


def reconcile_review(path: PathView, report: ReviewReport) -> ReviewResult:
    known = {s.concept_slug for s in path.steps}
    kept: list[ReviewIssue] = []
    for item in report.issues:
        slug = item.concept_slug.strip()
        if item.kind == "missing_concept":
            slug = ""                                               # A missing concept has no path slug to check.
        elif slug not in known:
            continue
        text = cut_at_word(item.description, 300)
        if text:
            kept.append(ReviewIssue(kind=item.kind, concept_slug=slug, description=text, severity=item.severity))
    kept.sort(key=lambda i: -i.severity)
    return ReviewResult(verdict=cut_at_word(report.verdict, 400), issues=kept[:MAX_ISSUES])


async def run_reviewer(profile: LearnerProfile | None, topics: list[str], path: PathView, *, provider: str, api_key: str) -> ReviewResult:
    """Audit the completed learning path."""
    result = await generate_structured(
        ReviewReport, provider=provider, api_key=api_key, system=load_prompt("reviewer"),
        user=build_review_message(profile, topics, path), tier=reviewer_tier_for(provider), max_tokens=4096,
        fallback_to_cheap=True, patience="background")
    reconciled = reconcile_review(path, result.value)
    reconciled.model = result.calls[-1].model
    return reconciled
