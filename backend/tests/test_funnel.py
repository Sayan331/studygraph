"""
test_funnel.py - the video-selection algorithm: budget never exceeded, cache is free, deterministic, sensible.
"""
import random

from app.algorithms.funnel import select_videos


def test_prefers_the_video_that_serves_many_concepts():
    scores = {"c1": {"big": 0.6, "a": 0.7}, "c2": {"big": 0.6, "b": 0.7}, "c3": {"big": 0.6, "c": 0.7}}
    r = select_videos(scores, set(), budget=1)
    assert r.fetch == ["big"] and r.covered == {"c1", "c2", "c3"}   # 1.8 total beats any single 0.7


def test_budget_is_a_hard_limit_and_leftovers_are_reported():
    scores = {f"c{i}": {f"v{i}": 0.5} for i in range(5)}
    r = select_videos(scores, set(), budget=2)
    assert len(r.fetch) == 2 and len(r.uncovered) == 3


def test_cached_videos_are_free_and_not_counted_against_the_budget():
    scores = {"c1": {"cached1": 0.9}, "c2": {"cached2": 0.8}, "c3": {"new": 0.5}}
    r = select_videos(scores, {"cached1", "cached2"}, budget=1)
    assert r.use_cached == ["cached1", "cached2"] and r.fetch == ["new"] and r.uncovered == set()


def test_does_not_fetch_a_video_that_adds_nothing_over_the_cache():
    scores = {"c1": {"cached": 0.9, "new": 0.4}}
    r = select_videos(scores, {"cached"}, budget=3)
    assert r.fetch == []


def test_fetches_a_better_video_for_a_concept_the_cache_only_covers_weakly():
    r = select_videos({"c1": {"cached": 0.2, "new": 0.9}}, {"cached"}, budget=1)
    assert r.fetch == ["new"]


def test_concepts_without_candidates_are_uncovered_and_zero_budget_fetches_nothing():
    r = select_videos({"c1": {}, "c2": {"v": 0.5}}, set(), budget=0)
    assert r.fetch == [] and r.uncovered == {"c1", "c2"}
    assert select_videos({}, set(), 3).fetch == []


def test_ties_are_broken_by_video_id_so_results_are_deterministic():
    scores = {"c1": {"b": 0.5, "a": 0.5}}
    assert select_videos(scores, set(), 1).fetch == ["a"]


def test_random_inputs_keep_the_invariants():
    for seed in range(60):
        rng = random.Random(seed)
        videos = [f"v{i}" for i in range(12)]
        scores = {f"c{i}": {v: rng.random() for v in rng.sample(videos, rng.randint(0, 5))} for i in range(rng.randint(0, 15))}
        cached = set(rng.sample(videos, rng.randint(0, 4)))
        budget = rng.randint(0, 6)
        r = select_videos(scores, cached, budget)
        assert len(r.fetch) <= budget and not (set(r.fetch) & cached) and len(set(r.fetch)) == len(r.fetch)
        assert r == select_videos(scores, cached, budget)
        assert r.covered | r.uncovered == set(scores) and not (r.covered & r.uncovered)
        bigger = select_videos(scores, cached, budget + 1)
        assert len(bigger.covered) >= len(r.covered)           # more budget never covers fewer concepts
