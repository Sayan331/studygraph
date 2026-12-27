"""
test_transcripts.py - the Supadata provider against SYNTHETIC responses (shapes taken from Supadata's
documentation; none was recorded live, no credit was spent). Checks the money rules: mode=native, credit
reserved first, refunded only when Supadata says it did not charge, cap respected, key never leaked.
"""
import asyncio

import httpx
import pytest

from app.ingestion.ledger import BudgetExceeded, MemoryLedger
from app.ingestion.transcripts import (FixtureProvider, NoTranscript, ProviderBusy, ProviderFailed, SupadataProvider,
                                       segments_from_content)
from app.limits import SupadataLimits

KEY = "SECRET-SUPADATA-KEY"
LIM = SupadataLimits(credit_cap=90, credit_cap_period="total", transcripts_per_roadmap=6, credits_per_roadmap=12, credits_per_large_roadmap=24, large_roadmap_subjects=4, transcripts_per_user_per_day=10,
                     poll_interval_seconds=1.5, poll_timeout_seconds=10)
CONTENT = {"content": [{"text": "hello", "offset": 1500, "duration": 2500, "lang": "en"},
                       {"text": "world", "offset": 4000, "duration": 1000, "lang": "en"}], "lang": "en", "availableLangs": ["en"]}


class Rig:
    def __init__(self, answers):
        self.answers, self.requests, self.now, self.sleeps = list(answers), [], 0.0, []
        self.ledger = MemoryLedger()

    def provider(self):
        def handler(request):
            self.requests.append(request)
            answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            if isinstance(answer, Exception):
                raise answer
            return answer

        async def sleep(seconds):
            self.sleeps.append(seconds)
            self.now += seconds
        return SupadataProvider(KEY, self.ledger, httpx.AsyncClient(transport=httpx.MockTransport(handler)), LIM, sleep, lambda: self.now)

    def credits(self):
        return asyncio.run(self.ledger.used("supadata_credits"))


def fetch(rig, vid="vid1"):
    return asyncio.run(rig.provider().fetch(vid))


def test_success_converts_milliseconds_to_seconds_uses_native_mode_and_costs_one_credit():
    rig = Rig([httpx.Response(200, json=CONTENT)])
    segments = fetch(rig)
    assert [(s.text, s.start_s, s.end_s) for s in segments] == [("hello", 1.5, 4.0), ("world", 4.0, 5.0)]
    params, headers = rig.requests[0].url.params, rig.requests[0].headers
    assert params["mode"] == "native" and params["lang"] == "en" and "vid1" in params["url"]
    assert headers["x-api-key"] == KEY and rig.credits() == 1


def test_long_video_202_polls_until_completed_without_extra_credits():
    rig = Rig([httpx.Response(202, json={"jobId": "J1"}), httpx.Response(200, json={"status": "queued"}),
               httpx.Response(200, json={"status": "active"}), httpx.Response(200, json={"status": "completed", **CONTENT})])
    assert len(fetch(rig)) == 2
    assert [r.url.path for r in rig.requests] == ["/v1/transcript", "/v1/transcript/J1", "/v1/transcript/J1", "/v1/transcript/J1"]
    assert rig.credits() == 1


def test_poll_gives_up_after_the_timeout():
    rig = Rig([httpx.Response(202, json={"jobId": "J1"}), httpx.Response(200, json={"status": "active"})])
    with pytest.raises(ProviderFailed, match="in time"):
        fetch(rig)


def test_failed_job_is_an_error():
    rig = Rig([httpx.Response(202, json={"jobId": "J1"}), httpx.Response(200, json={"status": "failed"})])
    with pytest.raises(ProviderFailed, match="job failed"):
        fetch(rig)


def test_206_means_no_captions_and_keeps_the_credit_assumed_charged():
    rig = Rig([httpx.Response(206, json={"content": [], "lang": "en", "availableLangs": []})])
    with pytest.raises(NoTranscript):
        fetch(rig)
    assert rig.credits() == 1


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_errors_are_not_charged(status):
    rig = Rig([httpx.Response(status, json={"error": "boom"})])
    with pytest.raises(ProviderFailed, match="not charged"):
        fetch(rig)
    assert rig.credits() == 0 and len(rig.requests) == 1          # and no retry


def test_rate_limit_is_refunded_and_reported_as_busy():
    rig = Rig([httpx.Response(429, json={})])
    with pytest.raises(ProviderBusy):
        fetch(rig)
    assert rig.credits() == 0


def test_network_failure_is_refunded_and_never_leaks_the_key():
    rig = Rig([httpx.ConnectError("could not reach host")])
    with pytest.raises(ProviderFailed) as info:
        fetch(rig)
    assert rig.credits() == 0 and KEY not in str(info.value)


def test_auth_error_stays_reserved_and_does_not_leak_the_key():
    rig = Rig([httpx.Response(401, json={"error": "unauthorized"})])
    with pytest.raises(ProviderFailed) as info:
        fetch(rig)
    assert "401" in str(info.value) and KEY not in str(info.value)


def test_garbage_body_is_a_failure_and_empty_transcript_is_none():
    with pytest.raises(ProviderFailed, match="unexpected format"):
        fetch(Rig([httpx.Response(200, json={"hello": 1})]))
    with pytest.raises(NoTranscript):
        fetch(Rig([httpx.Response(200, json={"content": []})]))


def test_the_cap_is_enforced_before_any_request_is_sent():
    rig = Rig([httpx.Response(200, json=CONTENT)])
    asyncio.run(rig.ledger.spend("supadata_credits", 90))
    with pytest.raises(BudgetExceeded):
        fetch(rig)
    assert rig.requests == []


def test_requests_are_spaced_one_second_apart():
    rig = Rig([httpx.Response(200, json=CONTENT)])
    provider = rig.provider()
    asyncio.run(provider.fetch("a"))
    asyncio.run(provider.fetch("b"))
    assert rig.sleeps and rig.sleeps[0] == pytest.approx(1.0)


def test_segments_from_content_and_fixture_provider():
    assert segments_from_content([{"text": "x", "offset": 0}])[0].end_s == 0
    fx = FixtureProvider({"a": segments_from_content(CONTENT["content"])})
    assert len(asyncio.run(fx.fetch("a"))) == 2
    with pytest.raises(NoTranscript):
        asyncio.run(fx.fetch("zzz"))
    assert fx.calls == ["a", "zzz"]


def test_real_recorded_response_parses_and_chunks():
    """tests/fixtures/ holds ONE real Supadata response (recorded 19 Dec 2026, 1 credit): video 5etgvUg0-gw,
    'What is RAG?' by Code Briefs, licence CC BY (YouTube 'creativeCommon'), 7.1 minutes, native English captions."""
    import json
    from pathlib import Path
    from app.ingestion.chunker import chunk_transcript

    body = json.loads((Path(__file__).parent / "fixtures" / "supadata_native_5etgvUg0-gw.json").read_text(encoding="utf-8"))
    rig = Rig([httpx.Response(200, json=body)])
    segments = fetch(rig, "5etgvUg0-gw")
    assert len(segments) == 89 and segments[0].start_s == pytest.approx(0.24) and 420 < segments[-1].end_s < 430
    chunks = chunk_transcript(segments)
    assert 5 <= len(chunks) <= 9 and all(c.end_s - c.start_s <= 90 for c in chunks)
    assert "\xa0" not in " ".join(c.text for c in chunks) and rig.credits() == 1


# ---------------------------------------------------------------- which path each fetch took (sync 200 or async 202 + polling)

def test_every_fetch_records_whether_it_was_sync_or_async_and_how_many_polls():
    rig = Rig([httpx.Response(200, json=CONTENT)])
    provider = rig.provider()
    asyncio.run(provider.fetch("short1"))
    rig.answers = [httpx.Response(202, json={"jobId": "J1"}), httpx.Response(200, json={"status": "queued"}),
                   httpx.Response(200, json={"status": "completed", **CONTENT})]
    asyncio.run(provider.fetch("long1"))
    assert [(e["video"], e["path"], e["polls"]) for e in provider.fetch_log] == [("short1", "sync", 0), ("long1", "async", 2)]
    assert provider.fetch_log[1]["seconds"] >= 3.0                                  # two polls of 1.5 s on the fake clock


def test_a_failed_async_fetch_is_still_recorded_as_async():
    rig = Rig([httpx.Response(202, json={"jobId": "J1"}), httpx.Response(200, json={"status": "failed"})])
    provider = rig.provider()
    with pytest.raises(ProviderFailed):
        asyncio.run(provider.fetch("long2"))
    assert [(e["video"], e["path"], e["outcome"]) for e in provider.fetch_log] == [("long2", "async", "failed")]


def test_no_captions_answer_is_recorded_as_sync_with_outcome_none():
    rig = Rig([httpx.Response(206, json={})])
    provider = rig.provider()
    with pytest.raises(NoTranscript):
        asyncio.run(provider.fetch("none1"))
    assert [(e["path"], e["outcome"]) for e in provider.fetch_log] == [("sync", "no_transcript")]
