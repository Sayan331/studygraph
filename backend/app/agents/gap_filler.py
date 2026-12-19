"""
gap_filler.py - the two small LLM jobs of the gap filler: pick useful web articles, and write a clearly labelled note.

Why this file exists:
- Searching and fetching are done by code (websearch.py, YouTube client, ledger). The model only judges snippets and writes short text.
- Articles: the model sees titles, links and the provider's short snippets (never a full page) and returns picks. Code keeps only real refs
  with relevance >= 2, drops YouTube links (videos have their own stage), de-duplicates, cuts lengths and builds the `FallbackItem`s.
  Our item holds a link, a section and OUR OWN summary: no page text.
- Note: the last resort. It is always labelled `NOTE_LABEL` so the learner can tell it from a real source.
- Both calls are cheap-tier and run inside background jobs only (rule: strong tier only in jobs; interactive never).
"""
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
    """True if `host` is one of `domains` or a subdomain of one (udemy.com matches www.udemy.com and business.udemy.com)."""
    return any(host == d or host.endswith("." + d) for d in (x.lower().removeprefix("www.") for x in domains))


def is_preferred(url: str) -> bool:
    """Official docs, engineering blogs and well-known references (limits.yaml gap_fill.preferred_*)."""
    cfg = get_limits().gap_fill
    host = _host(url)
    return host_matches(host, cfg.preferred_domains) or host.split(".")[0] in cfg.preferred_host_prefixes


def usable_results(results: list[SearchResult]) -> list[SearchResult]:
    """Web results worth showing to the model: not YouTube (videos have their own stage), not a course-sales or paywalled site, no repeats.
    Preferred sources come first (stable: the provider's order is kept inside each group), so they also win ties."""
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
    """True for titles like "Medium", "Medium.com" or "Towards Data Science | Medium": the title says where, not what."""
    words = re.sub(r"[^a-z0-9 ]+", " ", title.lower()).split()
    if not words:
        return True
    host_words = _site_words(_host(url))
    return len(words) <= 3 and all(w in host_words or w in {"com", "org", "home", "blog", "the"} for w in words) or "".join(words) in host_words


def title_from_url(url: str) -> str:
    """A readable title from the last path segment (".../intro-to-hnsw-3f9a8b2c1d" -> "Intro to hnsw"), or "" if there is none."""
    slug = [s for s in urlparse(url).path.split("/") if s][-1:] or [""]
    text = re.sub(r"\.(html?|php|aspx?)$", "", slug[0])
    text = re.sub(r"[-_ ]*[0-9a-f]{10,12}$", "", text)                       # Medium's trailing hex id
    words = [w for w in re.split(r"[-_+ ]+", text) if w and not w.isdigit()]
    return " ".join(words).capitalize() if len(words) >= 2 else ""


def real_title(title: str, url: str, section: str) -> str:
    """The page's own title, unless that is only the site's name; then the section heading the model named, else a title from the link."""
    if not is_site_name_only(title, url):
        return title.strip()
    return section.strip() or title_from_url(url) or title.strip()


def build_article_message(concept: Concept, results: list[SearchResult]) -> str:
    rows = "\n".join(f'<result ref="r{n}"><title>{r.title}</title><site>{_host(r.url)}</site><snippet>{r.snippet}</snippet></result>'
                     for n, r in enumerate(usable_results(results), start=1))
    return (f"<concept>\nTitle: {concept.title}\nAbout: {concept.description}\nKey terms: {', '.join(concept.key_terms) or 'none'}\n</concept>\n"
            f"<results>\n{rows}\n</results>")


def reconcile_articles(shown: list[SearchResult], picks: ArticlePicks, max_items: int) -> list[FallbackItem]:
    """`shown` is exactly the list the model saw (r1 = shown[0]). Keep real refs, relevance >= 2, best first, no repeats."""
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
        return []                                                       # nothing to judge: no LLM call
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
