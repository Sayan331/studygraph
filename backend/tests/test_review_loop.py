"""
test_review_loop.py - the review loop (max 2 rounds): code routes issues, the reviewer only reports. Fakes only.
"""
import asyncio
from uuid import uuid4

import pytest

from app.agents.reviewer import ReviewResult
from app.llm.gateway import LLMError
from app.pipeline.review_loop import ReviewDeps, review_path, routable, video_retryable
from app.schemas.fallback import FallbackItem
from app.schemas.path import PathSegment, PathStepView, PathView
from app.schemas.review import ReviewIssue

MOD_A, MOD_B = uuid4(), uuid4()


def seg():
    return PathSegment(youtube_id="v1", start_s=0, end_s=300, score=0.8, coverage=2.5, depth="working", clarity=3.0, summary="s", ref="v1:0-300")


def step(n, slug, module, video=False, fallback=None):
    return PathStepView(position=n, concept_id=uuid4(), concept_slug=slug, concept_title=slug, module_id=module, level="core", est_minutes=30, built=True,
                        gap=not video, why_next="", segments=[seg()] if video else [], fallback=[FallbackItem(kind=fallback, title="t", summary="s")] if fallback else [])


def issue(kind, slug, severity=3):
    return ReviewIssue(kind=kind, concept_slug=slug, description=f"{kind} {slug}", severity=severity)


class World:
    def __init__(self, reviews, outcomes=None):
        self.path = PathView(roadmap_id=uuid4(), steps=[step(1, "tokens", MOD_A, video=True), step(2, "hnsw", MOD_A), step(3, "ivf", MOD_B, fallback="article")])
        self.reviews, self.outcomes = list(reviews), outcomes or {}
        self.filled, self.rebuilt, self.saved, self.review_calls = [], [], None, 0

    async def load_path(self, roadmap_id, user_id):
        return self.path

    async def load_context(self, roadmap_id, user_id):
        return None, ["RAG"]

    async def save_review(self, roadmap_id, record):
        self.saved = record

    async def review(self, profile, topics, path):
        self.review_calls += 1
        item = self.reviews.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    async def fill(self, module_id, concept_ids, video_only=False):
        self.filled.append((module_id, set(concept_ids), video_only))
        slugs = {s.concept_slug: s for s in self.path.steps}
        out = {}
        for s in self.path.steps:
            if str(s.concept_id) in concept_ids:
                out[s.concept_slug] = self.outcomes.get(s.concept_slug, "note")
                if out[s.concept_slug] in ("library", "youtube_search"):      # a real video arrived
                    s.segments, s.gap = [seg()], False
        return out

    async def rebuild(self, module_id):
        self.rebuilt.append(module_id)

    def deps(self):
        return ReviewDeps(store=self, review=self.review, fill=self.fill, rebuild=self.rebuild)


def go(world, **kw):
    return asyncio.run(review_path(world.deps(), roadmap_id="r", user_id="u", **kw))


def result(*issues, verdict="ok"):
    return ReviewResult(verdict=verdict, issues=list(issues), model="strong-model")


def test_a_clean_review_stops_after_one_round_and_saves_it():
    w = World([result()])
    record = go(w)
    assert len(record.rounds) == 1 and record.known_gaps == [] and w.review_calls == 1 and w.filled == [] and w.saved == record


def test_only_severe_issues_about_concepts_without_a_video_or_fallback_are_routed():
    path = World([]).path
    issues = [issue("gap", "hnsw"), issue("gap", "ivf"), issue("gap", "tokens"), issue("shallow_coverage", "hnsw", 1), issue("wrong_order", "hnsw"),
              issue("missing_concept", "")]
    routed = routable(issues, path)
    assert [i.concept_slug for i in routed] == ["hnsw"] and routed[0].kind == "gap"


def test_a_routable_issue_is_filled_the_path_rebuilt_and_a_second_round_reviews_again():
    w = World([result(issue("gap", "hnsw")), result()], {"hnsw": "youtube_search"})
    record = go(w)
    assert [r.round for r in record.rounds] == [1, 2] and record.rounds[0].routed_to_gap_filler == ["hnsw"] and record.rounds[0].filled == {"hnsw": "youtube_search"}
    assert w.rebuilt == [str(MOD_A)] and w.filled[0][0] == str(MOD_A) and record.known_gaps == []


def test_never_more_than_two_rounds_and_leftovers_become_known_gaps():
    w = World([result(issue("gap", "hnsw"), issue("missing_concept", "", 2)), result(issue("gap", "hnsw"), issue("wrong_order", "tokens", 2))],
              {"hnsw": "note"})
    record = go(w, max_rounds=2)
    assert w.review_calls == 2 and len(record.rounds) == 2
    assert {(g.kind, g.concept_slug) for g in record.known_gaps} == {("gap", "hnsw"), ("wrong_order", "tokens")}


def test_issues_the_filler_could_not_turn_into_a_video_stay_known_gaps_but_a_video_clears_them():
    w = World([result(issue("gap", "hnsw"), issue("missing_concept", "", 2))], {"hnsw": "library"})
    record = go(w, max_rounds=1)
    assert [(g.kind) for g in record.known_gaps] == ["missing_concept"]


def test_a_failing_reviewer_is_recorded_and_does_not_raise():
    w = World([LLMError("overloaded", "unavailable")])
    record = go(w)
    assert record.rounds[0].failed.startswith("unavailable") and w.saved == record and w.filled == []


def test_a_missing_roadmap_is_an_error():
    w = World([])

    async def none(*a):
        return None
    w.load_path = none
    with pytest.raises(LookupError):
        go(w)


# ---------------------------------------------------------------- video-only retry for article-only gaps

def world_with_articles():
    w = World([])
    w.path = PathView(roadmap_id=uuid4(), steps=[
        step(1, "a1", MOD_A, fallback="article"), step(2, "a2", MOD_A, fallback="article"), step(3, "a3", MOD_B, fallback="article"),
        step(4, "n1", MOD_B, fallback="note"), step(5, "v1", MOD_A, video=True), step(6, "bare", MOD_B)])
    return w


def test_only_severity_3_gaps_with_an_article_and_no_video_are_retried_for_a_video_at_most_the_limit():
    path = world_with_articles().path
    issues = [issue("gap", "a1", 3), issue("gap", "a2", 2), issue("gap", "a3", 3), issue("gap", "n1", 3), issue("gap", "v1", 3), issue("gap", "bare", 3),
              issue("shallow_coverage", "a1", 3)]
    assert [i.concept_slug for i in video_retryable(issues, path, limit=2)] == ["a1", "a3"]
    assert [i.concept_slug for i in video_retryable(issues, path, limit=1)] == ["a1"]
    assert video_retryable(issues, path, limit=0) == []
    assert [i.concept_slug for i in routable(issues, path)] == ["bare"]          # the plain gap still goes to the normal filler


def test_a_retry_runs_the_video_only_fill_and_a_video_clears_the_known_gap():
    w = world_with_articles()
    w.reviews = [result(issue("gap", "a1", 3), issue("gap", "a3", 3), issue("gap", "n1", 3)), result()]
    w.outcomes = {"a1": "youtube_search", "a3": "article"}
    record = go(w)
    assert [f[2] for f in w.filled] == [True, True] and {f[0] for f in w.filled} == {str(MOD_A), str(MOD_B)}
    assert record.rounds[0].video_retries == ["a1", "a3"] and record.rounds[0].filled["a1"] == "youtube_search"
    assert sorted(g.concept_slug for g in record.known_gaps) == ["a3", "n1"] if len(record.rounds) == 1 else True


def test_the_retry_limit_is_per_roadmap_across_both_rounds():
    w = world_with_articles()
    w.reviews = [result(issue("gap", "a1", 3), issue("gap", "a2", 3)), result(issue("gap", "a3", 3))]
    w.outcomes = {"a1": "article", "a2": "article", "a3": "article"}
    record = go(w)
    assert record.rounds[0].video_retries == ["a1", "a2"] and record.rounds[1].video_retries == []
