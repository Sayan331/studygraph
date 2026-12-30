"""Find sources and write notes for uncovered concepts."""
import re
from urllib.parse import urlparse

from app.agents.channel_scout import concept_query  # noqa: F401  (re-exported for callers that build search queries)
from app.agents.educator import cut_at_word
from app.ingestion.websearch import SearchResult
from app.limits import get_limits
from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.fallback import ArticlePicks, FallbackItem, NoteDraft
from app.schemas.graph import Concept

NOTE_LABEL = "Written by StudyGraph"
MIN_RELEVANCE = 2
VIDEO_HOSTS = ("youtube.com", "youtu.be", "m.youtube.com")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def host_matches(host: str, domains: list[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in (x.lower().removeprefix("www.") for x in domains))


def is_preferred(url: str) -> bool:
    cfg = get_limits().gap_fill
    host = _host(url)
    return host_matches(host, cfg.preferred_domains) or host.split(".")[0] in cfg.preferred_host_prefixes


def usable_results(results: list[SearchResult]) -> list[SearchResult]:
    """Filter web results to sources suitable for notes."""
    blocked = get_limits().gap_fill.blocked_domains
    seen: set[str] = set()
    out = []
    for r in results:
        if _host(r.url) in VIDEO_HOSTS or host_matches(_host(r.url), blocked) or r.url in seen:
            continue
        seen.add(r.url)
        out.append(r)
    return sorted(out, key=lambda r: not is_preferred(r.url))


def _site_words(host: str) -> set[str]:
    labels = [p for p in host.split(".") if p not in {"com", "org", "net", "io", "co", "in", "dev", "ai", "www"}]
    return {w for label in labels for w in re.split(r"[-_]", label)} | {"".join(labels)}


def is_site_name_only(title: str, url: str) -> bool:
    """Detect titles that name only the site."""
    words = re.sub(r"[^a-z0-9 ]+", " ", title.lower()).split()
    if not words:
        return True
    host_words = _site_words(_host(url))
    return len(words) <= 3 and all(w in host_words or w in {"com", "org", "home", "blog", "the"} for w in words) or "".join(words) in host_words


def title_from_url(url: str) -> str:
    """Build a fallback title from a URL path."""
    slug = [s for s in urlparse(url).path.split("/") if s][-1:] or [""]
    text = re.sub(r"\.(html?|php|aspx?)$", "", slug[0])
    text = re.sub(r"[-_ ]*[0-9a-f]{10,12}$", "", text)                       # Remove Medium’s trailing hexadecimal ID.
    words = [w for w in re.split(r"[-_+ ]+", text) if w and not w.isdigit()]
    return " ".join(words).capitalize() if len(words) >= 2 else ""


def real_title(title: str, url: str, section: str) -> str:
    """Choose a useful title from page metadata or headings."""
    if not is_site_name_only(title, url):
        return title.strip()
    return section.strip() or title_from_url(url) or title.strip()


def build_article_message(concept: Concept, results: list[SearchResult]) -> str:
    rows = "\n".join(f'<result ref="r{n}"><title>{r.title}</title><site>{_host(r.url)}</site><snippet>{r.snippet}</snippet></result>'
                     for n, r in enumerate(usable_results(results), start=1))
    return (f"<concept>\nTitle: {concept.title}\nAbout: {concept.description}\nKey terms: {', '.join(concept.key_terms) or 'none'}\n</concept>\n"
            f"<results>\n{rows}\n</results>")


def reconcile_articles(shown: list[SearchResult], picks: ArticlePicks, max_items: int) -> list[FallbackItem]:
    """Keep relevant article refs that the model actually saw."""
    items: list[FallbackItem] = []
    seen: set[int] = set()
    for pick in sorted(picks.picks, key=lambda p: (-p.relevance, not is_preferred(shown[int(p.ref[1:]) - 1].url) if p.ref[1:].isdigit() and 0 < int(p.ref[1:]) <= len(shown) else True)):
        ref = pick.ref.strip().lower()
        if not (ref.startswith("r") and ref[1:].isdigit()):
            continue
        index = int(ref[1:]) - 1
        summary = cut_at_word(pick.summary, 300)
        if index in seen or not 0 <= index < len(shown) or pick.relevance < MIN_RELEVANCE or not summary:
            continue
        seen.add(index)
        section = cut_at_word(pick.section, 100)
        items.append(FallbackItem(kind="article", title=real_title(shown[index].title, shown[index].url, section), url=shown[index].url,
                                  domain=_host(shown[index].url), section=section, summary=summary, source="web_search"))
        if len(items) == max_items:
            break
    return items


async def run_article_picker(concept: Concept, results: list[SearchResult], *, provider: str, api_key: str, max_items: int) -> list[FallbackItem]:
    shown = usable_results(results)
    if not shown:
        return []
    result = await generate_structured(
        ArticlePicks, provider=provider, api_key=api_key, system=load_prompt("gap_filler_articles"),
        user=build_article_message(concept, results), tier="cheap", max_tokens=2048, patience="background")
    return reconcile_articles(shown, result.value, max_items)


async def run_note_writer(concept: Concept, *, provider: str, api_key: str) -> FallbackItem:
    user = (f"<concept>\nTitle: {concept.title}\nAbout: {concept.description}\nWhy it matters: {concept.why_it_matters}\n"
            f"Key terms: {', '.join(concept.key_terms) or 'none'}\n"
            f"Interview questions: {' | '.join(str(q) for q in concept.interview_questions) or 'none'}\n</concept>")
    result = await generate_structured(NoteDraft, provider=provider, api_key=api_key, system=load_prompt("gap_filler_note"), user=user,
                                       tier="cheap", max_tokens=1500, patience="background")
    text = cut_at_word(result.value.text, 700)
    if not text:
        raise ValueError("the note writer returned no text")
    return FallbackItem(kind="note", title=NOTE_LABEL, summary=text, source="studygraph")
