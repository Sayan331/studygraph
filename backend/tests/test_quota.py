"""
test_quota.py - the per-learner spending rules (app/quota.py): every rule as a plain function over plain numbers, the 429 answer, and an
inventory proving that every route which creates work asks `quota.admit` first with the right kind. The SQL that produces the numbers is proved against the
real database by `python -m scripts.smoke_quota_db`.
"""
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import quota
from app.api import deps
from app.auth import AuthUser
from app.db.quota_repo import Usage
from app.limits import get_limits
from app.main import app
from tests.test_route_access import KEY_HEADER, OWNER, PRIVATE, world  # noqa: F401  (the fake world used by the route tests)

LIMITS = get_limits()
Q = LIMITS.per_user
NOON = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def usage(**kw) -> Usage:
    return Usage(**kw)


def test_the_approved_numbers_are_in_the_limits_file():
    assert (Q.roadmaps_per_day, Q.jobs_per_day, Q.running_jobs, Q.supadata_credits_per_cycle, Q.web_searches_per_day, Q.youtube_searches_per_day) == (3, 8, 1, 30, 10, 5)
    assert Q.generate_jobs_per_day == 6
    assert (LIMITS.rate_limits.public_per_ip, LIMITS.rate_limits.read_per_user, LIMITS.rate_limits.job_per_user) == (60, 120, 10)


def test_a_fresh_learner_may_start_everything():
    for kind in quota.SPENDS:
        assert quota.decide(kind, usage(), LIMITS, NOON) is None, kind


def test_one_job_at_a_time_applies_to_every_kind():
    for kind in quota.SPENDS:
        refusal = quota.decide(kind, usage(running_jobs=1), LIMITS, NOON)
        assert refusal and "already have a job running" in refusal.message, kind


def test_three_roadmaps_a_day_and_the_reset_time():
    assert quota.decide("roadmap", usage(roadmaps_today=2), LIMITS, NOON) is None
    r = quota.decide("roadmap", usage(roadmaps_today=3), LIMITS, NOON)
    assert r and "3 roadmaps today" in r.message and "in about 12 hours" in r.message and r.retry_after_seconds == 12 * 3600
    assert quota.decide("build_path", usage(roadmaps_today=3), LIMITS, NOON) is None            # roadmaps and jobs are separate budgets


def test_eight_jobs_a_day_for_work_kinds_only():
    for kind in quota.COUNTS_AS_JOB:
        assert quota.decide(kind, usage(jobs_today=7), LIMITS, NOON) is None
        assert "8 jobs today" in quota.decide(kind, usage(jobs_today=8), LIMITS, NOON).message
    assert quota.decide("roadmap", usage(jobs_today=99), LIMITS, NOON) is None
    assert quota.decide("retry", usage(jobs_today=99), LIMITS, NOON) is None


def test_six_generate_jobs_a_day_retries_included_and_only_for_roadmap_and_retry():
    for kind in ("roadmap", "retry"):
        assert quota.decide(kind, usage(generates_today=5), LIMITS, NOON) is None, kind
        r = quota.decide(kind, usage(generates_today=6), LIMITS, NOON)
        assert r and "6 roadmap-building attempts today" in r.message and "retries count" in r.message and "in about 12 hours" in r.message, kind
        assert r.retry_after_seconds == 12 * 3600
    for kind in quota.COUNTS_AS_JOB:                                                             # work on an existing roadmap is a different budget
        assert quota.decide(kind, usage(generates_today=99), LIMITS, NOON) is None, kind


def test_the_generate_cap_is_independent_of_the_roadmap_cap_and_a_running_job_comes_first():
    # 3 roadmaps made but only 2 generate jobs (one roadmap failed empty and was not counted): the roadmap cap is what refuses a 4th roadmap, not the generate cap
    r = quota.decide("roadmap", usage(roadmaps_today=3, generates_today=4), LIMITS, NOON)
    assert r and "3 roadmaps today" in r.message
    # a learner who abandoned failed roadmaps (roadmaps_today stays 0) is still stopped by the generate cap
    r = quota.decide("roadmap", usage(roadmaps_today=0, generates_today=6), LIMITS, NOON)
    assert r and "roadmap-building attempts" in r.message
    r = quota.decide("retry", usage(running_jobs=1, generates_today=6), LIMITS, NOON)
    assert r and "already have a job running" in r.message


def test_a_generate_job_with_web_credits_counts_toward_the_daily_web_searches():
    """quota_repo sums web_credits_used over SPENDING_KINDS; `generate` must be in it, or creation's Tavily credits never reach the per-learner number."""
    from app.db import quota_repo
    assert "generate" in quota_repo.SPENDING_KINDS
    r = quota.decide("fill_gaps", usage(web_searches_today=10), LIMITS, NOON)                    # e.g. 4 from two creations + 6 from gap filling
    assert r and "10 web searches" in r.message


def test_monthly_credits_block_only_the_kinds_that_spend_them_and_say_when_they_reset():
    full = usage(credits_this_cycle=30)
    for kind in ("resolve_module", "fill_gaps", "regenerate_node", "run_roadmap"):
        r = quota.decide(kind, full, LIMITS, NOON)
        assert r and "30 transcript credits" in r.message and "17 Jan 2027" in r.message, kind
    for kind in ("roadmap", "build_path", "retry"):
        assert quota.decide(kind, full, LIMITS, NOON) is None, kind                               # reading, ticking and building paths from the library stay possible
    assert quota.decide("resolve_module", usage(credits_this_cycle=29), LIMITS, NOON) is None


def test_the_cycle_reset_date_is_the_next_17th():
    assert quota.next_cycle_reset(date(2026, 12, 20), 17) == date(2027, 1, 17)
    assert quota.next_cycle_reset(date(2026, 12, 17), 17) == date(2027, 1, 17)
    assert quota.next_cycle_reset(date(2026, 12, 16), 17) == date(2026, 12, 17)
    assert quota.next_cycle_reset(date(2027, 1, 20), 17) == date(2027, 2, 17)


def test_daily_web_and_youtube_search_caps():
    r = quota.decide("fill_gaps", usage(web_searches_today=10), LIMITS, NOON)
    assert r and "10 web searches" in r.message
    r = quota.decide("run_roadmap", usage(youtube_searches_today=5), LIMITS, NOON)
    assert r and "5 YouTube searches" in r.message
    assert quota.decide("resolve_module", usage(web_searches_today=10, youtube_searches_today=5), LIMITS, NOON) is None      # resolve uses neither
    assert quota.decide("fill_gaps", usage(web_searches_today=9, youtube_searches_today=4), LIMITS, NOON) is None


def test_just_before_midnight_the_wait_is_short_and_never_zero():
    late = datetime(2026, 12, 20, 23, 59, 30, tzinfo=timezone.utc)
    r = quota.decide("roadmap", usage(roadmaps_today=3), LIMITS, late)
    assert r.retry_after_seconds == 30 and "in under an hour" in r.message


def test_project_questions_have_their_own_daily_limit():
    r = quota.decide("project_questions", usage(question_jobs_today=30), LIMITS, NOON)
    assert r and "30 notes or project question jobs" in r.message
    assert quota.decide("project_questions", usage(question_jobs_today=29, jobs_today=8, roadmaps_today=3), LIMITS, NOON) is None
    assert quota.decide("build_path", usage(question_jobs_today=30), LIMITS, NOON) is None
    assert quota.decide("project_questions", usage(running_jobs=1), LIMITS, NOON)          # one job at a time, projects included


def test_unknown_kind_is_a_programming_error():
    with pytest.raises(ValueError):
        quota.decide("mystery", usage(), LIMITS, NOON)


def test_a_refusal_becomes_429_with_retry_after():
    err = quota.refusal_error(quota.Refusal("nope", 90))
    assert err.status_code == 429 and err.detail == "nope" and err.headers == {"Retry-After": "90"}


# ---------------------------------------------------------------- admit() reads usage, locks, and refuses

def test_admit_locks_reads_and_raises(monkeypatch, real_admit):
    import asyncio
    from fastapi import HTTPException
    from app.db import quota_repo
    calls = []

    async def lock(session, uid):
        calls.append(("lock", uid))

    async def usage_of(session, uid, cycle_start, stuck):
        calls.append(("usage", uid, cycle_start.tzinfo is not None, stuck))
        return Usage(roadmaps_today=3)

    monkeypatch.setattr(quota_repo, "lock_user", lock)
    monkeypatch.setattr(quota_repo, "usage_of", usage_of)
    with pytest.raises(HTTPException) as err:
        asyncio.run(quota.admit(None, "u1", "roadmap"))
    assert err.value.status_code == 429
    assert calls == [("lock", "u1"), ("usage", "u1", True, 20)]            # lock first, then read: the order is the whole point of the lock
    asyncio.run(quota.admit(None, "u1", "build_path"))                      # same numbers, a kind that has room: no error


# ---------------------------------------------------------------- every route that creates work asks admit() first

WORK_ROUTES = [
    ("POST", "/roadmaps", {"topics": ["RAG"]}, "roadmap"),
    ("POST", f"/roadmaps/{PRIVATE.id}/resolve", {"module_id": str(PRIVATE.module)}, "resolve_module"),
    ("POST", f"/roadmaps/{PRIVATE.id}/path", {"module_id": str(PRIVATE.module)}, "build_path"),
    ("POST", f"/roadmaps/{PRIVATE.id}/run", None, "run_roadmap"),
    ("POST", f"/roadmaps/{PRIVATE.id}/prepare", {"module_id": str(PRIVATE.module)}, "run_roadmap"),
    ("POST", f"/roadmaps/{PRIVATE.id}/fill_gaps", {"module_id": str(PRIVATE.module)}, "fill_gaps"),
    ("POST", f"/nodes/{PRIVATE.concept}/regenerate", None, "regenerate_node"),
    ("POST", f"/jobs/{PRIVATE.job}/retry", None, "retry"),
    ("POST", "/projects", {"kind": "repo", "repo": "asha/notes"}, "project_questions"),
    ("POST", f"/projects/{PRIVATE.project}/continue", None, "project_questions"),
    ("POST", f"/projects/{PRIVATE.project}/questions", {"chain": "scale"}, "project_questions"),
    ("POST", "/subjects/build", {"form": {}, "scope": "some", "subjects": [{"name": "RAG", "ticked": True}]}, "roadmap"),
    ("POST", f"/subjects/plans/{PRIVATE.id}/continue", None, "build_stages"),
    ("POST", f"/subjects/plans/{PRIVATE.id}/stages/rag/notes", None, "write_notes"),
]


@pytest.mark.parametrize("method,path,body,kind", WORK_ROUTES, ids=[f"{m} {p.split('/')[-1]} -> {k}" for m, p, _, k in WORK_ROUTES])
def test_each_work_route_admits_with_its_kind_and_a_refusal_starts_nothing(world, monkeypatch, method, path, body, kind):  # noqa: F811
    world.identity = OWNER
    asked: list[tuple[str, str]] = []
    refuse = {"on": False}

    async def admit(session, user_id, k):
        asked.append((user_id, k))
        if refuse["on"]:
            raise quota.refusal_error(quota.Refusal("Daily limit reached.", 120))

    monkeypatch.setattr(quota, "admit", admit)
    c = TestClient(app)
    assert c.request(method, path, json=body, headers=KEY_HEADER).status_code == 202
    assert asked == [(OWNER, kind)] and len(world.tasks) == 1
    refuse["on"] = True
    r = c.request(method, path, json=body, headers=KEY_HEADER)
    assert r.status_code == 429 and r.json()["detail"] == "Daily limit reached." and r.headers["Retry-After"] == "120"
    assert len(world.tasks) == 1                                                # the refused request started nothing


def test_work_routes_table_covers_every_route_that_makes_a_job():
    """A new POST route that creates a job must be added to WORK_ROUTES (or be deliberately LLM-only, listed here)."""
    llm_only_or_not_work = {("POST", "/keys/test"), ("POST", "/roadmaps/profile"), ("POST", "/projects/{project_id}/questions/{question_id}/reason"),
                            ("POST", "/subjects/find"), ("POST", "/subjects/match"),          # at most a model call: no job, nothing stored
                            ("POST", "/subjects/plans/{roadmap_id}/pack/{stage}/{part}"),     # takes a pasted answer: no job, no model call
                            ("POST", "/subjects/plans/{roadmap_id}/stop")}                   # stops jobs, starts none
    from tests.test_route_access import ROUTES
    posts = {(m, p) for (m, p) in ROUTES if m == "POST"}
    templated = {(m, p.replace(str(PRIVATE.id), "{roadmap_id}").replace(str(PRIVATE.concept), "{concept_id}").replace(str(PRIVATE.job), "{job_id}")
                  .replace(str(PRIVATE.project), "{project_id}").replace("/stages/rag/", "/stages/{stage}/")) for m, p, _, _ in WORK_ROUTES}
    assert posts - llm_only_or_not_work == templated
