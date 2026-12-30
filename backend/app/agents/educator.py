"""Write next-step guidance and review segment choices."""
import re
from dataclasses import dataclass, field

from app.limits import PathLimits, get_limits
from app.llm.gateway import educator_tier_for
from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.path import EducatorBatch, PathSegment, VideoInfo
from app.schemas.profile import LearnerProfile

# Treat punctuation followed by a capital or digit as a sentence boundary.
SENTENCE_END = re.compile(r"""[.!?]["')\]]*(?=\s+["'(]?[A-Z0-9]|$)""")
ABBREVIATIONS = ("e.g.", "i.e.", "vs.", "etc.")   # A dot inside an abbreviation is not a sentence boundary.


@dataclass
class EducatorInput:
    slug: str
    title: str
    level: str
    description: str
    est_minutes: int | None
    segments: list[PathSegment]
    gap: bool


@dataclass
class EducatorResult:
    why_next: dict[str, str] = field(default_factory=dict)
    vetoes: dict[str, tuple[str, str]] = field(default_factory=dict)
    segments_reviewed: int = 0
    vetoes_rejected: int = 0
    model: str = ""

    @property
    def veto_rate(self) -> float:
        return round(len(self.vetoes) / self.segments_reviewed, 4) if self.segments_reviewed else 0.0


def cut_at_word(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:- ") + "..."


def keep_whole_sentences(text: str, limit: int) -> str:
    """Trim text only at whole sentence boundaries."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    kept = ""
    for match in SENTENCE_END.finditer(text):
        if match.end() > limit:
            break
        if not text[:match.end()].lower().endswith(ABBREVIATIONS):
            kept = text[:match.end()]
    return kept


def build_user_message(profile: LearnerProfile | None, module_title: str, steps: list[EducatorInput], videos: dict[str, VideoInfo]) -> str:
    if profile is None:
        learner = "No profile is available."
    else:
        levels = "; ".join(f"{d.domain}: {d.level}" for d in profile.levels)
        learner = f"Levels: {levels}\nKnows already: {', '.join(profile.known_concepts) or 'nothing stated'}\nTarget depth: {profile.target_depth}"
    blocks = []
    for number, step in enumerate(steps, start=1):
        head = (f'<step n="{number}" slug="{step.slug}" level="{step.level}" minutes="{step.est_minutes or "?"}">\n'
                f"Concept: {step.title}\nAbout: {step.description}\n")
        if step.gap or not step.segments:
            blocks.append(head + "<gap/>\n</step>")
            continue
        lines = []
        for s in step.segments:
            video = videos.get(s.youtube_id)
            title = f"{video.title} ({video.channel_title})" if video else s.youtube_id
            minutes = round((s.end_s - s.start_s) / 60, 1)
            lines.append(f'<segment ref="{s.ref}" role="{s.role}" minutes="{minutes}" score="{s.score}" depth="{s.depth}">'
                         f"Video: {title}\nSummary: {s.summary or '(none)'}</segment>")
        blocks.append(head + "\n".join(lines) + "\n</step>")
    return f"<learner>\n{learner}\n</learner>\n<module>\n{module_title}\n</module>\n<steps>\n" + "\n".join(blocks) + "\n</steps>"


def reconcile(steps: list[EducatorInput], batch: EducatorBatch, limits: PathLimits | None = None) -> EducatorResult:
    """Keep valid educator output within veto and text limits."""
    limits = limits or get_limits().path
    known = {s.slug: s for s in steps}
    result = EducatorResult(segments_reviewed=sum(len(s.segments) for s in steps))
    seen: set[str] = set()
    for item in batch.steps:
        step = known.get(item.slug.strip())
        if step is None or step.slug in seen:
            continue
        seen.add(step.slug)
        line = keep_whole_sentences(item.why_next, limits.why_next_max_chars)
        if line:
            result.why_next[step.slug] = line
        ref = item.veto_ref.strip()
        if not ref:
            continue
        valid = any(s.ref == ref for s in step.segments) and bool(item.veto_reason.strip())
        if not valid or limits.max_vetoes_per_concept < 1:
            result.vetoes_rejected += 1
            continue
        result.vetoes[step.slug] = (ref, cut_at_word(item.veto_reason, 200))
    return result


async def run_educator(profile: LearnerProfile | None, module_title: str, steps: list[EducatorInput], videos: dict[str, VideoInfo],
                       *, provider: str, api_key: str) -> EducatorResult:
    result = await generate_structured(
        EducatorBatch, provider=provider, api_key=api_key, system=load_prompt("educator"),
        user=build_user_message(profile, module_title, steps, videos), tier=educator_tier_for(provider), max_tokens=4096,
        patience="background")
    reconciled = reconcile(steps, result.value)
    reconciled.model = result.calls[-1].model
    return reconciled
