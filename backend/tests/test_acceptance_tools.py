"""
test_acceptance_tools.py - the measuring and judging logic of the server acceptance scripts (no network, no database, no server).

Why it exists: these scripts decide whether a rented server is kept or cancelled, so the arithmetic and the pass/fail rules are tested here.
"""
import asyncio

import pytest

from scripts import accept_burst, accept_db, accept_embed, accept_job, check_proxy

PROC_STAT = "cpu  100 0 50 800 20 0 10 20 0 0\ncpu0 25 0 12 200 5 0 2 5 0 0\n"


def test_parse_cpu_times_reads_the_first_line_only():
    times = accept_embed.parse_cpu_times(PROC_STAT)
    assert times == {"user": 100, "nice": 0, "system": 50, "idle": 800, "iowait": 20, "irq": 0, "softirq": 10, "steal": 20}


def test_parse_cpu_times_rejects_other_text():
    with pytest.raises(ValueError):
        accept_embed.parse_cpu_times("hello world")


def test_steal_percent_is_the_stolen_share_of_the_time_between_two_readings():
    before = {"user": 100, "idle": 800, "steal": 20}
    after = {"user": 300, "idle": 1600, "steal": 100}          # 1080 ticks passed, 80 of them stolen
    assert accept_embed.steal_percent(before, after) == pytest.approx(7.41, abs=0.01)


def test_steal_percent_is_zero_when_no_time_passed():
    same = {"user": 1, "idle": 1, "steal": 1}
    assert accept_embed.steal_percent(same, same) == 0.0


def test_video_hours_uses_the_end_of_the_last_line():
    assert accept_embed.video_hours([10.0, 1800.0, 3600.0]) == 1.0
    assert accept_embed.video_hours([]) == 0.0


def run(speed, memory):
    return {"seconds_per_video_hour": speed, "peak_memory_mb": memory}


def test_a_fast_light_run_passes():
    assert accept_embed.evaluate([run(8.0, 700)])["passed"]


def test_the_slower_of_two_runs_decides():
    verdict = accept_embed.evaluate([run(8.0, 700), run(26.0, 650)])
    assert not verdict["passed"] and not verdict["speed_ok"] and verdict["memory_ok"]
    assert verdict["worst_seconds_per_video_hour"] == 26.0


def test_too_much_memory_fails_even_when_fast():
    verdict = accept_embed.evaluate([run(5.0, 850)])
    assert not verdict["passed"] and verdict["speed_ok"] and not verdict["memory_ok"]


def test_the_limits_are_the_agreed_ones():
    assert accept_embed.PEAK_MEMORY_LIMIT_MB == 800 and accept_embed.SECONDS_PER_VIDEO_HOUR_LIMIT == 25.0


def test_summarize_gives_median_p95_and_max():
    summary = accept_db.summarize([float(i) for i in range(1, 201)])          # 1..200 ms
    assert summary == {"count": 200, "median_ms": 100.5, "p95_ms": 190.0, "max_ms": 200.0}


def test_summarize_of_one_value_and_of_nothing():
    assert accept_db.summarize([4.0])["p95_ms"] == 4.0
    with pytest.raises(ValueError):
        accept_db.summarize([])


def test_database_sanity_mark_is_a_median_under_15_ms_because_server_and_database_share_a_region():
    assert accept_db.database_verdict({"median_ms": 14.9})
    assert not accept_db.database_verdict({"median_ms": 15.0})


def test_the_server_itself_gets_the_stricter_page_marks_and_a_public_address_the_looser():
    for url in ("http://127.0.0.1:8000", "http://localhost:8000", "http://api:8000"):
        assert accept_db.limits_for(url) == accept_db.SERVER_PAGE_LIMITS_MS
    assert accept_db.limits_for("https://api.studygraph.sayansadhukhan.dev") == accept_db.PUBLIC_PAGE_LIMITS_MS
    assert accept_db.SERVER_PAGE_LIMITS_MS["median_ms"] < accept_db.PUBLIC_PAGE_LIMITS_MS["median_ms"]


def test_a_page_passes_only_when_both_the_median_and_the_p95_are_inside_the_marks():
    limits = {"median_ms": 800.0, "p95_ms": 1500.0}
    assert accept_db.page_verdict({"median_ms": 800.0, "p95_ms": 1500.0}, limits)
    assert not accept_db.page_verdict({"median_ms": 801.0, "p95_ms": 900.0}, limits)
    assert not accept_db.page_verdict({"median_ms": 300.0, "p95_ms": 1500.1}, limits)


def test_distance_cost_is_query_time_minus_what_the_same_queries_cost_next_door():
    assert accept_job.distance_cost_seconds(query_seconds=30.0, statements=400) == pytest.approx(28.8)
    assert accept_job.distance_cost_seconds(query_seconds=0.5, statements=400) == 0.0          # never negative


def test_the_job_script_refuses_the_public_sample_and_unknown_roadmaps():
    class Session:
        def __init__(self, row):
            self.row = row

        async def execute(self, *_):
            row = self.row
            return type("R", (), {"first": lambda _self: row})()

    assert asyncio.run(accept_job.owner_of(Session(("owner-id", False)), "r")) == "owner-id"
    with pytest.raises(SystemExit, match="public sample"):
        asyncio.run(accept_job.owner_of(Session(("owner-id", True)), "r"))
    with pytest.raises(SystemExit, match="not found"):
        asyncio.run(accept_job.owner_of(Session(None), "r"))


def test_job_verdict_needs_a_finished_job_in_time_with_a_small_distance_share():
    assert accept_job.job_verdict("done", 300.0, 20.0)["passed"]                  # 6.7 %
    assert not accept_job.job_verdict("done", 300.0, 31.0)["passed"]              # 10.3 %
    assert not accept_job.job_verdict("failed", 300.0, 1.0)["passed"]
    slow = accept_job.job_verdict("done", 901.0, 1.0)
    assert not slow["passed"] and not slow["in_time"]


def test_the_query_meter_counts_statements_and_adds_up_their_time():
    from sqlalchemy import create_engine, text

    engine = create_engine("sqlite://")

    class AsyncLike:                       # the meter listens on engine.sync_engine, which a real async engine has
        sync_engine = engine

    meter = accept_job.QueryMeter(AsyncLike())
    with engine.connect() as conn:
        for _ in range(5):
            conn.execute(text("select 1"))
    assert meter.statements == 5 and meter.seconds > 0


def test_the_job_script_refuses_to_run_without_the_no_spend_switch(monkeypatch):
    monkeypatch.delenv("STUDYGRAPH_ZERO_BUDGET", raising=False)
    monkeypatch.setattr("sys.argv", ["accept_job", "--roadmap", "x"])
    with pytest.raises(SystemExit, match="STUDYGRAPH_ZERO_BUDGET"):
        accept_job.main()


def test_spoof_check_passes_only_when_a_429_appears():
    assert check_proxy.spoof_verdict([200] * 60 + [429] * 15)
    assert not check_proxy.spoof_verdict([200] * 75)             # the forged addresses were believed


def test_burst_check_needs_200s_first_then_a_429():
    assert check_proxy.burst_verdict([200] * 60 + [429] * 10, limit=60)
    assert not check_proxy.burst_verdict([429] * 70, limit=60)                  # already limited before we started
    assert not check_proxy.burst_verdict([200] * 70, limit=60)                  # never limited
    assert not check_proxy.burst_verdict([200] * 65 + [429] * 5, limit=60)      # more served than the limit allows


# ---- the CPU burst test ----

def test_speed_in_seconds_per_video_hour_follows_from_the_round_time():
    # 100 chunks in 20 s, and a video-hour holds 65 chunks -> 13 s of work per video-hour
    assert accept_burst.seconds_per_video_hour(20.0, 100, 65.0) == pytest.approx(13.0)


def test_the_knee_is_where_the_speed_falls_and_stays_down():
    fast, slow = 10.0, 40.0
    assert accept_burst.find_knee([fast] * 10 + [slow] * 10) == 10
    assert accept_burst.find_knee([fast] * 20) is None


def test_a_short_dip_is_not_a_knee_but_a_lasting_one_is():
    speeds = [10.0] * 6 + [40.0, 40.0] + [10.0] * 6              # two slow rounds only: below the 3 in a row needed
    assert accept_burst.find_knee(speeds) is None
    assert accept_burst.find_knee([10.0] * 6 + [40.0, 40.0, 40.0] + [10.0] * 3) == 6


def test_find_knee_needs_enough_rounds():
    assert accept_burst.find_knee([10.0, 10.0, 10.0, 40.0]) is None


def make_rounds(speeds, seconds_each=60.0):
    return [{"round": i + 1, "elapsed_s": (i + 1) * seconds_each, "speed": s} for i, s in enumerate(speeds)]


def test_summary_compares_the_opening_speed_with_the_last_quarter_and_dates_the_knee():
    summary = accept_burst.summarize_rounds(make_rounds([10.0] * 12 + [50.0] * 12))
    assert summary["burst_s_per_video_hour"] == 10.0 and summary["sustained_s_per_video_hour"] == 50.0
    assert summary["slowdown_ratio"] == 5.0 and summary["knee_round"] == 12 and summary["knee_after_minutes"] == 13.0


def test_a_machine_that_never_slows_down_has_no_knee_and_a_ratio_of_one():
    summary = accept_burst.summarize_rounds(make_rounds([12.0] * 20))
    assert summary["knee_round"] is None and summary["slowdown_ratio"] == 1.0


def test_too_few_rounds_cannot_be_judged():
    with pytest.raises(ValueError):
        accept_burst.summarize_rounds(make_rounds([10.0, 10.0, 10.0]))


def test_burst_verdict_needs_a_fast_start_and_a_sustained_speed_inside_the_marks():
    assert accept_burst.burst_verdict({"burst_s_per_video_hour": 20.0, "sustained_s_per_video_hour": 55.0})["passed"]
    slow_start = accept_burst.burst_verdict({"burst_s_per_video_hour": 26.0, "sustained_s_per_video_hour": 30.0})
    assert not slow_start["passed"] and not slow_start["burst_ok"] and slow_start["sustained_ok"]
    throttled = accept_burst.burst_verdict({"burst_s_per_video_hour": 15.0, "sustained_s_per_video_hour": 61.0})
    assert not throttled["passed"] and throttled["burst_ok"] and not throttled["sustained_ok"]


def test_the_burst_marks_are_the_agreed_ones():
    assert accept_burst.BURST_LIMIT_S_PER_VIDEO_HOUR == 25.0 and accept_burst.SUSTAINED_LIMIT_S_PER_VIDEO_HOUR == 60.0
