"""
findings.py - checks what a model says it found in a project (pure functions).

Why this file exists:
- A model can name a file that does not exist or "quote" words that were never written. Every finding must point at words that really are in
  the text we sent, or it is thrown away.
- Code works out the line numbers itself and keeps its own copy of those lines, so what a learner sees is the project's text, not the model's.
- A decision's name is model text: it keeps only what was done. The "why" must come as a quote, never inside the name.
"""
import re

from app.algorithms import claims
from app.limits import ProjectLimits
from app.schemas.projects import Finding, FindingsAnswer, Passage

MIN_QUOTE = 10           # characters without spaces: a shorter "quote" matches anywhere and shows nothing
_IGNORED = "*`"          # Markdown marks a model often leaves out when it copies a sentence
_WHY_IN_NAME = re.compile(r"(?i)\s*[,;:(\-]?\s*\b(?:because|since|so that|in order to|due to|for better|for faster|to avoid|to improve|to reduce|to make)\b.*$")


def _flat(text: str) -> tuple[str, list[int]]:
    """The text in one case with runs of space made one space, and the line number of every character of it."""
    chars: list[str] = []
    lines: list[int] = []
    line = 1
    for char in text:
        if char.isspace():
            if chars and chars[-1] != " ":
                chars.append(" ")
                lines.append(line)
            if char == "\n":
                line += 1
        elif char not in _IGNORED:
            for small in char.lower():
                chars.append(small)
                lines.append(line)
    return "".join(chars), lines


def locate(quote: str, text: str) -> tuple[int, int] | None:
    """The first and last line on which the quoted words stand, or None if the text does not contain them."""
    wanted = _flat(quote.strip())[0].strip()
    if len(wanted.replace(" ", "")) < MIN_QUOTE:
        return None
    flat, lines = _flat(text)
    at = flat.find(wanted)
    return None if at < 0 else (lines[at], lines[at + len(wanted) - 1])


def passage(file: str, quote: str, sources: dict[str, str], limit: int) -> Passage | None:
    """Our own copy of the lines the quote stands on."""
    text = sources.get(file.strip())
    found = locate(quote, text) if text else None
    if not found:
        return None
    start, end = found
    own = "\n".join(text.split("\n")[start - 1:end]).strip()
    if len(own) > limit:
        wanted = " ".join(quote.split())
        own = wanted if len(wanted) <= limit else wanted[:limit - 3].rstrip() + "..."
    return Passage(file=file.strip(), start=start, end=end, quote=own)


def _name(text: str, known: claims.Known, limit: int, *, decision: bool) -> str:
    name = " ".join(text.split())
    if decision:
        name = _WHY_IN_NAME.sub("", name)
    name = claims.clean(name, known)[0]
    return name[:limit].rstrip(" .,;:-")


def check(answer: FindingsAnswer, sources: dict[str, str], known: claims.Known, limits: ProjectLimits) -> tuple[list[Finding], int]:
    """(the findings that point at real words, how many were thrown away because they did not)."""
    out: list[Finding] = []
    dropped = 0
    groups = (("technology", "t", answer.technologies, limits.max_technologies),
              ("concept", "c", answer.concepts, limits.max_concepts),
              ("decision", "d", answer.decisions, limits.max_decisions))
    for kind, prefix, items, most in groups:
        seen: set[str] = set()
        count = 0
        for item in items:
            if count == most:
                break
            decision = kind == "decision"
            name = _name(item.decision if decision else item.name, known, 200 if decision else 80, decision=decision)
            where = passage(item.file, item.quote, sources, limits.quote_chars)
            if where is None:
                dropped += 1
                continue
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            count += 1
            reason = None
            if decision and item.reason_quote.strip():
                reason = passage(item.reason_file or item.file, item.reason_quote, sources, limits.quote_chars)
                dropped += reason is None
            out.append(Finding(id=f"{prefix}{count}", kind=kind, name=name, reason=reason, **where.model_dump()))
    return out, dropped
