"""
test_reviewer.py - the reviewer agent (strict-interviewer audit of the whole path): input from summaries only, answer validated by code.
"""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.agents import reviewer
from app.agents.reviewer import build_review_message, reconcile_review, run_reviewer
from app.llm.gateway import reviewer_tier_for
from app.schemas.fallback import FallbackItem
from app.schemas.path import PathSegment, PathStepView, PathView
from app.schemas.review import ReviewIssue, ReviewReport


def seg(ref="v1:0-300"):
    return PathSegment(youtube_id="v1", start_s=0, end_s=300, score=0.8, coverage=2.5, depth="working", clarity=3.0, summary="Explains tokens.", ref=ref)


def step(n, slug, segments=(), fallback=(), gap=None):
    return PathStepView(position=n, concept_slug=slug, concept_title=slug.title(), module_id=uuid4(), level="core", est_minutes=30,
                        gap=(not segments) if gap is None else gap, why_next="Builds on the last step.", segments=list(segments), fallback=list(fallback))


def path():
    return PathView(roadmap_id=uuid4(), steps=[step(1, "tokens", [seg()]), step(2, "hnsw"),
                                               step(3, "ivf", fallback=[FallbackItem(kind="note", title="Written by StudyGraph", summary="n", source="studygraph")])])


def issue(kind="gap", slug="hnsw", severity=2, text="No video for HNSW."):
    return ReviewIssue(kind=kind, concept_slug=slug, description=text, severity=severity)


def test_the_message_shows_order_gaps_fallbacks_and_summaries_but_no_transcripts():
    msg = build_review_message(None, ["RAG"], path())
    assert msg.index('slug="tokens"') < msg.index('slug="hnsw"') < msg.index('slug="ivf"')
    assert "Explains tokens." in msg and "<gap/>" in msg and 'fallback="note"' in msg and "RAG" in msg


def test_unknown_concepts_are_dropped_but_missing_concept_may_have_no_slug():
    out = reconcile_review(path(), ReviewReport(verdict="ok", issues=[issue(slug="nope"), issue("missing_concept", "", text="Nothing on reranking."), issue(slug="hnsw")]))
    assert [(i.kind, i.concept_slug) for i in out.issues] == [("missing_concept", ""), ("gap", "hnsw")]


def test_issues_are_sorted_by_severity_cut_to_length_and_capped():
    many = [issue(slug="tokens", severity=1, text="x" * 600)] + [issue(slug="hnsw", severity=3)] * 30
    out = reconcile_review(path(), ReviewReport(verdict="v" * 900, issues=many))
    assert out.issues[0].severity == 3 and len(out.issues) <= 12 and len(out.verdict) <= 403
    assert all(len(i.description) <= 303 for i in out.issues)


def test_the_reviewer_uses_the_configured_tier_with_the_cheap_fallback(monkeypatch):
    seen = {}

    async def fake(schema, **kw):
        seen.update(kw)
        return SimpleNamespace(value=ReviewReport(verdict="fine", issues=[issue()]), calls=[SimpleNamespace(model="m")])

    monkeypatch.setattr(reviewer, "generate_structured", fake)
    out = asyncio.run(run_reviewer(None, ["RAG"], path(), provider="gemini", api_key="k"))
    assert seen["tier"] == reviewer_tier_for("gemini") == "strong" and seen["fallback_to_cheap"] is True and seen["patience"] == "background"
    assert out.model == "m" and out.issues[0].concept_slug == "hnsw"


def test_both_configured_providers_review_with_the_strong_tier():
    assert reviewer_tier_for("anthropic") == "strong" and reviewer_tier_for("unknown-provider") == "strong"


def test_a_reviewer_from_another_provider_can_be_passed_explicitly(monkeypatch):
    seen = {}

    async def fake(schema, **kw):
        seen.update(kw)
        return SimpleNamespace(value=ReviewReport(verdict="", issues=[]), calls=[SimpleNamespace(model="m")])

    monkeypatch.setattr(reviewer, "generate_structured", fake)
    asyncio.run(run_reviewer(None, [], path(), provider="anthropic", api_key="other-key"))
    assert seen["provider"] == "anthropic" and seen["api_key"] == "other-key" and seen["tier"] == "strong"
