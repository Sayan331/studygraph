"""
test_article_quality.py - gap-filler article quality rules: a configurable blocklist of course-sales sites,
preference for docs and engineering blogs, and real titles instead of bare site names ("Medium"). Pure functions, no network.
"""
from app.agents import gap_filler as gf
from app.ingestion.websearch import SearchResult
from app.limits import get_limits
from app.schemas.fallback import ArticlePick, ArticlePicks


def r(title, url):
    return SearchResult(title=title, url=url, snippet="s")


def test_course_sales_sites_are_blocked_including_subdomains():
    results = [r("Course", "https://www.linkedin.com/learning/rag-basics"), r("Course", "https://udemy.com/course/rag"),
               r("Course", "https://business.udemy.com/x"), r("Course", "https://www.coursera.org/learn/rag"), r("Docs", "https://docs.pinecone.io/guides")]
    assert [x.url for x in gf.usable_results(results)] == ["https://docs.pinecone.io/guides"]


def test_a_look_alike_host_is_not_blocked():
    assert gf.host_matches("notudemy.com", ["udemy.com"]) is False and gf.host_matches("www.udemy.com", ["udemy.com"]) is True


def test_blocklist_comes_from_limits_yaml():
    blocked = get_limits().gap_fill.blocked_domains
    assert {"linkedin.com", "udemy.com", "coursera.org"} <= set(blocked)


def test_preferred_sources_are_listed_first_and_order_is_otherwise_kept():
    results = [r("A blog", "https://someone.blog/a"), r("HF", "https://huggingface.co/docs/x"), r("B blog", "https://other.dev/b"), r("Eng", "https://engineering.example.com/p")]
    assert [x.title for x in gf.usable_results(results)] == ["HF", "Eng", "A blog", "B blog"]


def test_preferred_wins_a_relevance_tie_but_not_a_higher_relevance():
    shown = [r("Generic", "https://someone.blog/a"), r("Docs", "https://docs.python.org/3/x"), r("Generic2", "https://other.dev/b")]
    picks = ArticlePicks(picks=[ArticlePick(ref="r1", relevance=2, summary="a"), ArticlePick(ref="r2", relevance=2, summary="b"), ArticlePick(ref="r3", relevance=3, summary="c")])
    assert [i.title for i in gf.reconcile_articles(shown, picks, 3)] == ["Generic2", "Docs", "Generic"]


def test_site_name_only_titles_are_detected():
    for title, url in [("Medium", "https://medium.com/@x/intro-to-hnsw-3f9a8b2c1d4e"), ("medium.com", "https://medium.com/p/1"),
                       ("Substack", "https://someone.substack.com/p/x"), ("", "https://a.com/x")]:
        assert gf.is_site_name_only(title, url), title
    for title, url in [("How HNSW works", "https://medium.com/x"), ("Medium-sized language models explained", "https://example.com/y"), ("Attention is all you need", "https://arxiv.org/abs/1706.03762")]:
        assert not gf.is_site_name_only(title, url), title


def test_title_from_url_makes_a_readable_title():
    assert gf.title_from_url("https://medium.com/@x/intro-to-hnsw-3f9a8b2c1d4e") == "Intro to hnsw"
    assert gf.title_from_url("https://example.com/guides/vector_search_basics.html") == "Vector search basics"
    assert gf.title_from_url("https://example.com/") == ""


def test_real_title_prefers_the_page_title_then_the_section_then_the_link():
    assert gf.real_title("How HNSW works", "https://medium.com/x", "Intro") == "How HNSW works"
    assert gf.real_title("Medium", "https://medium.com/@x/intro-to-hnsw-3f9a8b2c1d4e", "Building the graph") == "Building the graph"
    assert gf.real_title("Medium", "https://medium.com/@x/intro-to-hnsw-3f9a8b2c1d4e", "") == "Intro to hnsw"
    assert gf.real_title("Medium", "https://medium.com/", "") == "Medium"             # nothing better exists


def test_reconciled_articles_carry_the_domain_separately_and_a_real_title():
    shown = [r("Medium", "https://www.medium.com/@x/intro-to-hnsw-3f9a8b2c1d4e")]
    item = gf.reconcile_articles(shown, ArticlePicks(picks=[ArticlePick(ref="r1", relevance=3, summary="Explains layers.", section="Layer construction")]), 2)[0]
    assert (item.title, item.domain, item.section) == ("Layer construction", "medium.com", "Layer construction")
