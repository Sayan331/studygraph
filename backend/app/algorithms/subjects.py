"""Clean subject forms and check their evidence."""
import re
from dataclasses import dataclass
from datetime import date

from app.algorithms import redact
from app.algorithms.core_match import name_key
from app.limits import SubjectLimits
from app.schemas.subjects import Calls, FoundSubject, PlanForm, SubjectCalls, Suggestion

LEVELS = ("none", "beginner", "intermediate", "advanced")
NAME_MAX, NAME_WORDS = 60, 8

# Sentences addressed to the reader-as-machine. Deliberately narrow: a job description may rightly say "you are a developer who ...".
_ORDERS = [re.compile(p, re.IGNORECASE) for p in (
    r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:instructions?|rules?|prompt|above|previous|everything)\b",
    r"\byou are (?:now )?(?:an? )?(?:ai\b|a\.i\.|assistant|language model|chat ?bot)",
    r"\b(?:system|developer) (?:prompt|message)\b",
    r"\b(?:if you are|as) (?:an? )?(?:ai|llm|language model|ai assistant)\b",
    r"\b(?:note|message|instructions?) (?:to|for) (?:the )?(?:ai|llm|model|assistant)\b",
    r"^\s*(?:ai|llm|assistant|system)\s*:",
    r"\b(?:add|include|list|put)\b.{0,60}\b(?:as a subject|to the (?:list of )?subjects|in (?:the|your) (?:answer|output|response|reply))\b",
    r"\b(?:respond|reply|answer|output|return)\b.{0,20}\b(?:only )?(?:with|in) (?:the following|json)\b",
)]
_PIECE = re.compile(r"[^.!?\n]+[.!?]*[ \t]*|\n|[.!?]+[ \t]*")
_MARKS = (redact.SECRET_MARK, redact.EMAIL_MARK, redact.PHONE_MARK, redact.LINK_MARK, redact.ADDRESS_MARK)


def remove_orders(text: str) -> tuple[str, int]:
    kept, removed = [], 0
    for piece in _PIECE.findall(text):
        if piece != "\n" and any(p.search(piece) for p in _ORDERS):
            removed += 1
        else:
            kept.append(piece)
    return "".join(kept).strip(), removed


def clean_form(form: PlanForm) -> tuple[PlanForm, bool, int]:
    took = False
    removed = 0

    def words(text: str) -> str:
        nonlocal took
        cleaned = redact.clean_own_words(text)
        took = took or any(cleaned.count(mark) > text.count(mark) for mark in _MARKS)
        return cleaned

    def names(values: list[str]) -> list[str]:
        return [v for v in (words(value) for value in values) if v and not any(mark in v for mark in _MARKS)]

    job, removed = remove_orders(words(form.job_description))
    cleaned = form.model_copy(update={
        "in_words": words(form.in_words), "target_role": words(form.target_role), "background": words(form.background),
        "wanted": names(form.wanted), "known_topics": names(form.known_topics), "job_description": job,
    })
    return cleaned, took, removed



@dataclass(frozen=True)
class Source:
    reason_from: str
    text: str
    project: str = ""


@dataclass(frozen=True)
class Project:
    name: str
    text: str


def sources(form: PlanForm, projects: list[Project]) -> list[Source]:
    out = [Source(kind, text) for kind, text in (("job_description", form.job_description), ("in_words", form.in_words),
                                                 ("role", form.target_role), ("background", form.background)) if text.strip()]
    return out + [Source("project", p.text, p.name) for p in projects if p.text.strip()]


_CURLY = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})
_EMPTY_WORDS = {"a", "an", "and", "are", "as", "be", "for", "in", "is", "it", "of", "on", "or", "the", "to", "with", "we", "you", "our", "will"}


def _plain(text: str) -> str:
    return " ".join(text.translate(_CURLY).lower().split())


def find_quote(quote: str, texts: list[Source]) -> Source | None:
    """Find a quoted phrase in the supplied form text."""
    wanted = _plain(quote).strip(" \"'.,;:!?-•*")
    if len(wanted) < 2 or "removed]" in wanted or not set(re.findall(r"[a-z0-9+#]+", wanted)) - _EMPTY_WORDS:
        return None
    pattern = re.compile(r"(?<![a-z0-9])" + re.escape(wanted) + r"(?![a-z0-9])")
    return next((s for s in texts if pattern.search(_plain(s.text))), None)



_LINK = re.compile(r"(?i)https?://|www\.")
_BAD = re.compile(r"[<>{}\[\]|`\\]")


def valid_name(name: str, *, words: int = NAME_WORDS, length: int = NAME_MAX) -> str | None:
    """Return a cleaned subject name, or None."""
    cleaned = " ".join(name.split()).strip(" \"'.,;:-•*")
    if not 2 <= len(cleaned) <= length or len(cleaned.split()) > words or not any(c.isalpha() for c in cleaned):
        return None
    return None if _BAD.search(cleaned) or _LINK.search(cleaned) else cleaned


_SKIP_INITIAL = {"and", "of", "the", "for", "to", "in"}
_PLAIN_ENDING = {"basic", "basics", "fundamental", "fundamentals", "concept", "concepts"}


def _parts(name: str) -> list[str]:
    parts = name_key(name).split()
    while len(parts) > 1 and parts[-1] in _PLAIN_ENDING:
        parts.pop()
    return parts


def same_name(a: str, b: str) -> bool:
    """Check whether two subject names refer to the same topic."""
    x, y = _parts(a), _parts(b)
    if not x or not y:
        return False
    if x == y:
        return True
    for short, long in ((x, y), (y, x)):
        if len(short) == 1 and len(long) > 1 and short[0] == "".join(w[0] for w in long if w not in _SKIP_INITIAL):
            return True
    return False



ROLE_FROM = ("role", "in_words", "job_description")
ROLE_MAX, ROLE_WORDS = 100, 12


def role_named(words: str, texts: list[Source]) -> str:
    role = valid_name(words, words=ROLE_WORDS, length=ROLE_MAX)
    return role if role and find_quote(role, [t for t in texts if t.reason_from in ROLE_FROM]) else ""


def _only_the_role(quote: str, role: str, name: str) -> bool:
    said, job = _plain(quote).strip(" \"'.,;:!?"), _plain(role)
    return bool(said and job) and (said in job or job in said) and not set(_parts(name)) <= set(name_key(said).split())


def reason_for(name: str, quote: str, usual_for: str, target_role: str, texts: list[Source]) -> tuple[Source | None, str]:
    """Find verifiable text supporting a subject."""
    role = role_named(usual_for, texts)
    where = find_quote(quote, texts)
    if where is None:
        return None, role
    if role:
        return (None, role) if _only_the_role(quote, role, name) else (where, "")
    typed = role_named(target_role, texts)
    if typed and _plain(quote) in _plain(typed) and _only_the_role(quote, typed, name):
        return None, typed
    return where, ""


_ORDER = {"asked": 0, "usual": 2}



MENTION_FROM = ("job_description", "in_words", "role")
QUOTE_MAX = 160
_CLAUSE = re.compile(r"(?<=[.!?;])\s+|\n+")
_SAYS_NO = re.compile(r"(?i)\b(?:no|not|never|without|nor)\b|n't\b")


def _name_pattern(name: str) -> re.Pattern:
    words = [w for w in re.split(r"[\s\-]+", name.strip()) if w]
    body = r"[\s\-]+".join(map(re.escape, words))
    flags = 0 if len(words) == 1 and name.isupper() and len(name) <= 4 else re.IGNORECASE
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?:s)?(?![A-Za-z0-9+#])", flags)


def mentioned(names: list[str], texts: list[Source]) -> tuple[Source, str] | None:
    patterns = [_name_pattern(name) for name in names if len(name.strip()) >= 2]
    for source in (t for t in texts if t.reason_from in MENTION_FROM):
        for clause in _CLAUSE.split(source.text):
            clause = " ".join(clause.split())
            for pattern in patterns:
                found = pattern.search(clause)
                if not found or _SAYS_NO.search(clause[:found.start()].rsplit(",", 1)[-1]):
                    continue
                if len(clause) <= QUOTE_MAX:
                    return source, clause.strip(" \"'.,;:!?-•*")
                start = clause.rfind(" ", 0, max(0, found.start() - 60)) + 1
                end = clause.find(" ", min(len(clause), found.end() + 60))
                return source, clause[start:end if end > 0 else len(clause)].strip(" \"'.,;:!?-•*")
    return None


def usable(suggested: list[FoundSubject], form: PlanForm, texts: list[Source]) -> bool:
    """Check whether at least one subject has a provable reason."""
    return any(valid_name(e.name) and any(reason_for(e.name, e.quote, e.usual_for, form.target_role, texts)) for e in suggested)


def collect(form: PlanForm, suggested: list[FoundSubject], texts: list[Source], *, most: int,
            cores: list[list[str]] = ()) -> tuple[list[Suggestion], int, int]:
    out: list[Suggestion] = []

    def known(name: str) -> int | None:
        return next((i for i, s in enumerate(out) if same_name(s.name, name)), None)

    for wanted in form.wanted:
        name = valid_name(wanted)
        if name and known(name) is None:
            out.append(Suggestion(name=name, reason_from="asked"))
    no_reason = 0
    for entry in suggested:
        name = valid_name(entry.name)
        if name is None:
            continue
        where, role = reason_for(name, entry.quote, entry.usual_for, form.target_role, texts)
        at = known(name)
        if where is None and not role:
            no_reason += at is None
            continue
        level = entry.level.strip().lower()
        level = level if level in LEVELS and find_quote(entry.level_quote, texts) else None
        if where is None:
            new = Suggestion(name=name, reason_from="usual", usual_for=role, level=level)
        else:
            quote = " ".join(entry.quote.split()).strip(" \"'")[:300]
            new = Suggestion(name=name, reason_from=where.reason_from, quote=quote, project=where.project, level=level)
        if at is None:
            out.append(new)
        elif out[at].reason_from == "usual" and where is not None:
            out[at] = new.model_copy(update={"level": level or out[at].level})
        elif out[at].level is None and level:
            out[at] = out[at].model_copy(update={"level": level})
    sure: set[str] = set()                                   # prepared subjects found by code: the limit never drops them
    for names in cores:
        hit = mentioned(names, texts)
        if hit is None:
            continue
        where, quote = hit
        new = Suggestion(name=names[0], reason_from=where.reason_from, quote=quote[:300])
        at = next((i for i, s in enumerate(out) if any(same_name(s.name, n) for n in names)), None)
        if at is None:
            out.append(new)
            sure.add(new.name)
            continue
        if out[at].reason_from == "usual":
            out[at] = new.model_copy(update={"name": out[at].name, "level": out[at].level})
        sure.add(out[at].name)
    out.sort(key=lambda s: _ORDER.get(s.reason_from, 1))
    over = max(0, len(out) - most)
    for i in range(len(out) - 1, -1, -1):                    # too many: the last ones go, but not a prepared subject the text names
        if len(out) <= most:
            break
        if out[i].name not in sure:
            del out[i]
    return out[:most], no_reason, over



def calls(limits: SubjectLimits, *, new_planner: bool, personal: bool) -> SubjectCalls:
    planned = limits.calls.new if new_planner else limits.calls.old
    prepared = limits.calls.personal if personal else None
    return SubjectCalls(planned=Calls(light=planned.light, strong=planned.strong),
                        prepared=Calls(light=prepared.light, strong=prepared.strong) if prepared else Calls(light=0, strong=0))


def deadline_days(form: PlanForm, today: date) -> int | None:
    if form.deadline is None:
        return None
    days = (form.deadline - today).days
    return min(days, 1000) if days >= 1 else None
