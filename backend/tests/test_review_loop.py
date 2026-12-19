"""
test_review_loop.py - the review loop (max 2 rounds): code routes issues, the reviewer only reports. Fakes only.
"""
import asyncio
from uuid import uuid4

import pytest

from app.agents.reviewer import ReviewResult
from app.llm.gateway import LLMError
from app.pipeline.review_loop import ReviewDeps, review_path, routable
from app.schemas.fallback import FallbackItem
from app.schemas.path import PathSegment, PathStepView, PathView
from app.schemas.review import ReviewIssue

MOD_A, MOD_B = uuid4(), uuid4()


def seg():
    return PathSegment(youtube_id="v1", start_s=0, end_s=300, score=0.8, coverage=2.5, depth="working", clarity=3.0, summary="s", ref="v1:0-300")


def step(n, slug, module, video=False, fallback=None):
    return PathStepView(position=n, concept_id=uuid4(), concept_slug=slug, concept_title=slug, module_id=module, level="core", est_minutes=30,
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

    async def fill(self, module_id, concept_ids):
        self.filled.append((module_id, set(concept_ids)))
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
