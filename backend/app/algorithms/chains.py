"""
chains.py - the six question chains, the three labels, and what happens to a question before it is kept (pure functions).

Why this file exists:
- Code decides how many questions there are and what label each one has; the model only writes them.
- The label is the promise to the learner: "Your repo says why" only when a passage that states the reason was found and checked.
- A question that repeats one already there is dropped, and a question or answer that claims more than the project shows loses those words.
"""
from dataclasses import dataclass

from app.algorithms import claims, promises
from app.schemas.projects import Finding, Label, QuestionAnswer

CHAINS = (("theory", "The theory behind what you used"), ("decisions", "Each important design decision"),
          ("alternatives", "Why this and not that"), ("breaks", "What breaks"), ("scale", "How it scales"), ("testing", "How you tested it"))
CHAIN_IDS = tuple(chain for chain, _ in CHAINS)
TITLES = dict(CHAINS)
WHY_CHAINS = {"decisions", "alternatives"}
# What each kind asks, so that two kinds do not turn out as the same questions.
ANGLES = {"theory": "how something that was used works, in general",
          "decisions": "one choice that was made: what was chosen, and why",
          "alternatives": "one other thing that could have been used instead, named in the question, and how the two compare",
          "breaks": "one thing that can fail or go wrong, and what happens then",
          "scale": "what changes with much more data, more users or more load",
          "testing": "how one would know that one part works correctly"}
NO_ANSWER = "I could not write this answer without adding facts your project does not show."


def label_for(chain: str, finding: Finding | None) -> Label | None:
    """Theory, failure, scale and testing questions that are not about one finding carry no label: there is no "why" to find."""
    if chain in WHY_CHAINS and finding and finding.reason:
        return "repo_says"
    if finding:
        return "seen_in_code"
    return "no_reason" if chain in WHY_CHAINS else None


def _plain(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))          # the embedder's vectors have length 1, so this is the cosine


@dataclass
class Draft:
    question: str
    answer: str
    interviewer_checks: str
    common_mistake: str
    label: Label | None
    finding: Finding | None


async def drafts(chain: str, written: list[QuestionAnswer], findings: list[Finding], known: claims.Known, existing: list[str], *, most: int,
           embed=None, similar: float = 1.0) -> tuple[list[Draft], int]:
    """(the questions to keep, at most `most`; how many were dropped as repeats or for claiming too much)."""
    by_id = {f.id: f for f in findings}
    seen = {_plain(q) for q in existing}
    vectors = list(await embed(existing)) if embed and existing else []
    out: list[Draft] = []
    dropped = 0
    for item in written:
        if len(out) == most:
            break
        finding = by_id.get(item.about.strip())
        label = label_for(chain, finding)
        reason = finding.reason.quote if label == "repo_says" else ""
        question, changed = claims.clean(item.question, known, reason=reason, asking=True)
        if changed or len(question) < 8 or _plain(question) in seen:
            dropped += 1
            continue
        if embed:
            vector = (await embed([question]))[0]
            if any(_dot(vector, other) >= similar for other in vectors):
                dropped += 1
                continue
            vectors.append(vector)
        seen.add(_plain(question))
        answer = promises.honest(claims.answer(item.answer, known, reason=reason)[0], question)
        if len(answer) >= 20 and chain in WHY_CHAINS and label != "repo_says" and "[Your reason:" not in answer:
            answer = f"{answer[:2400]} {claims.REASON_BLANK}"          # no reason is written anywhere: theirs is the one to give
        out.append(Draft(question=question[:400], answer=answer[:2500] if len(answer) >= 20 else NO_ANSWER,
                         interviewer_checks=claims.clean(item.interviewer_checks, known, reason=reason)[0][:400],
                         common_mistake=claims.clean(item.common_mistake, known, reason=reason)[0][:400],
                         label=label, finding=finding))
    return out, dropped
