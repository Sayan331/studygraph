"""
test_limits.py - config/limits.yaml loads, and nonsense values are rejected loudly.

Why: these numbers guard real quotas (YouTube units, the 100 Supadata credits). A typo must stop the app at
startup, not overspend silently.
"""
import copy

import pytest
import yaml
from pydantic import ValidationError

from app.limits import LIMITS_FILE, Limits, get_limits


def _raw() -> dict:
    return yaml.safe_load(LIMITS_FILE.read_text(encoding="utf-8"))


def test_shipped_file_loads_with_the_agreed_values():
    lim = get_limits()
    assert lim.supadata.credit_cap == 90 and lim.supadata.credit_cap_period == "monthly" and lim.supadata.credit_reset_day == 17   # confirmed from the dashboard 20 Dec
    assert lim.supadata.transcripts_per_roadmap == 6 and lim.supadata.transcripts_per_user_per_day == 10
    assert lim.youtube.daily_unit_cap == 8000 and lim.youtube.search_fallback_per_roadmap == 3
    assert (lim.chunking.min_seconds, lim.chunking.max_seconds, lim.chunking.overlap_seconds) == (60, 90, 15)
    assert lim.embedding.dimensions == 384 and lim.scout.top_k_per_concept == 3 and lim.scout.min_similarity == 0.70
    assert lim.funnel.chapter_only_per_resolve == 2 and lim.funnel.unflagged_caption_weight == 0.95 and lim.mapper.max_chunks_to_judge == 8 and lim.mapper.max_chunks_per_video == 6 and lim.mapper.retrieve_top_chunks == 18 and lim.mapper.candidate_pool == 200


def _with(section, key, value) -> dict:
    raw = copy.deepcopy(_raw())
    raw[section][key] = value
    return raw


@pytest.mark.parametrize("section,key,value", [
    ("supadata", "credit_cap", -1),
    ("supadata", "credit_cap_period", "week"),
    ("supadata", "credit_reset_day", 31),             # must exist in every month
    ("youtube", "daily_unit_cap", 20_000),            # more than the free quota
    ("chunking", "overlap_seconds", 60),              # not smaller than min_seconds
    ("chunking", "min_seconds", 120),                 # larger than max_seconds
    ("embedding", "dimensions", 768),                 # the database column is vector(384)
    ("scoring", "coverage", 0.9),                     # weights no longer add up to 1
    ("scout", "top_k_per_concept", 0),
])
def test_nonsense_values_are_rejected(section, key, value):
    with pytest.raises(ValidationError):
        Limits.model_validate(_with(section, key, value))


def test_missing_section_is_rejected():
    raw = _raw()
    del raw["supadata"]
    with pytest.raises(ValidationError):
        Limits.model_validate(raw)


def test_path_limits_ship_with_the_agreed_values_and_reject_nonsense():
    lim = get_limits().path
    assert (lim.follow_up_max_minutes, lim.follow_ups_per_concept, lim.max_vetoes_per_concept, lim.merge_gap_minutes) == (8, 1, 1, 3) and lim.score_tie_margin == 0.02
    raw = copy.deepcopy(_raw())
    raw["path"]["follow_up_max_minutes"] = 0
    with pytest.raises(ValidationError):
        Limits.model_validate(raw)
    raw = copy.deepcopy(_raw())
    del raw["path"]
    with pytest.raises(ValidationError):
        Limits.model_validate(raw)


def test_m5_decisions_of_20_dec_are_in_the_file():
    lim = get_limits()
    assert lim.web_search.per_roadmap == 30 and lim.web_search.monthly_cap == 800
    assert lim.supadata.credits_per_roadmap == 12 and "credits_per_large_roadmap" not in lim.supadata.model_dump() and lim.run.eager_modules == 2 and lim.review.video_retries_per_roadmap == 2
