"""
test_planning_overload.py - the planning job when the provider is overloaded or refuses the key, and what it records about failed calls.

Why: the profile step and the market analyst used the short retries meant for a person waiting at the screen, so a few seconds of
overload failed a whole job. Here the REAL profiler, market analyst, gateway and job runner run; only the provider call, the sleeping,
the architect and the database are faked. The last tests check the HTTP status that is recorded, against a small local "provider".
"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from app.agents import market_analyst, profiler
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError
from app.pipeline import runner
from tests.test_runner import SECRET, _job_updates, world  # noqa: F401  (`world` is a fixture)

REAL_BUILD_PROFILE, REAL_ANALYSE = profiler.build_profile, market_analyst.analyse
BACKGROUND_WAITS = [5, 15, 30, 60]

PROFILE = {"levels": [{"domain": "RAG", "level": "none", "reason": "nothing said"}], "target_depth": "core",
           "feasibility": "comfortable", "feasibility_note": "Fits."}
MARKET = {"domain": "RAG", "skills": [{"skill": "retrieval", "category": "fundamental", "weight": 0.9}]}


def _reply(value):
    usage = SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(value)), finish_reason="stop")], usage=usage)


def _overload():
    return gateway.litellm.ServiceUnavailableError("overloaded", "gemini", "x")


@pytest.fixture
def provider(world, monkeypatch):
    """Real agents on a scripted provider. `p.failures[step]` lists the errors to raise before that step answers;
    `p.asked` and `p.waits` record the requests made and the seconds the job would have slept."""
    monkeypatch.setattr(runner.profiler, "build_profile", REAL_BUILD_PROFILE)
    monkeypatch.setattr(runner.market_analyst, "analyse", REAL_ANALYSE)
    monkeypatch.setattr(runner, "market_search", lambda *_a: None)
    p = SimpleNamespace(failures={"profile": [], "market": []}, asked=[], waits=[], world=world)

    async def fake_completion(**kwargs):
        step = "profile" if "feasibility_note" in kwargs["messages"][0]["content"] else "market"
        p.asked.append(step)
        if p.failures[step]:
            raise p.failures[step].pop(0)
        return _reply(PROFILE if step == "profile" else MARKET)

    async def fake_sleep(seconds):
        p.waits.append(seconds)

    monkeypatch.setattr(gateway.litellm, "acompletion", fake_completion)
    monkeypatch.setattr(gateway.asyncio, "sleep", fake_sleep)
    return p


def test_a_short_overload_at_either_step_no_longer_fails_the_job(provider):
    provider.failures = {"profile": [_overload() for _ in range(3)], "market": [_overload() for _ in range(4)]}
    provider.world.run()
    final = _job_updates(provider.world)[-1]
    assert (final["status"], final["error"]) == ("done", None)
    assert provider.asked == ["profile"] * 4 + ["market"] * 5
    assert provider.waits == BACKGROUND_WAITS[:3] + BACKGROUND_WAITS
    assert final["counts"]["failed_calls"] == 7
    assert final["counts"]["failed_by_reason"] == {"unavailable": 7}


def test_a_long_overload_fails_the_job_after_the_last_wait_and_records_why(provider):
    provider.failures["market"] = [_overload() for _ in range(20)]
    provider.world.run()
    final = _job_updates(provider.world)[-1]
    assert final["status"] == "failed" and "unavailable" in final["error"]
    assert provider.asked == ["profile"] + ["market"] * 5           # one try and four retries, then stop
    assert provider.waits == BACKGROUND_WAITS
    assert final["counts"]["failed_by_reason"] == {"unavailable": 5}


def test_a_bad_key_fails_at_once_and_the_key_is_not_stored(provider):
    provider.failures["profile"] = [gateway.litellm.AuthenticationError("bad key " + SECRET, "gemini", "x")]
    provider.world.run()
    final = _job_updates(provider.world)[-1]
    assert final["status"] == "needs_key"
    assert provider.asked == ["profile"] and provider.waits == []   # no retry, no wait
    assert final["counts"]["failed_by_reason"] == {"auth": 1}
    assert SECRET not in repr(provider.world.log)


def test_the_job_deadline_still_ends_a_job_that_is_waiting_to_retry(provider, monkeypatch):
    provider.failures["market"] = [_overload() for _ in range(20)]

    async def long_wait(_seconds):
        await asyncio.get_running_loop().create_future()            # never finishes by itself

    monkeypatch.setattr(gateway.asyncio, "sleep", long_wait)
    provider.world.run(deadline_seconds=0.2)
    final = _job_updates(provider.world)[-1]
    assert final["status"] == "failed" and "deadline" in final["error"]
    assert final["counts"]["failed_by_reason"] == {"unavailable": 1}


def test_tally_counts_failures_by_kind_and_status_and_leaves_the_field_out_when_nothing_failed():
    def record(ok, kind=None, status=None):
        return CallRecord(model="m", ok=ok, seconds=0.1, error_kind=kind, status=status)
    failed = [record(False, "unavailable", 503), record(False, "unavailable", 503), record(False, "unavailable", 500),
              record(False, "rate_limit", 429), record(False, "timeout")]
    counts = runner.tally(failed + [record(True)], "gemini")
    assert counts["failed_by_reason"] == {"unavailable:503": 2, "unavailable:500": 1, "rate_limit:429": 1, "timeout": 1}
    assert counts["failed_calls"] == 5
    assert "failed_by_reason" not in runner.tally([record(True)], "gemini")


class _FakeProvider(BaseHTTPRequestHandler):
    status = 503

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        body = json.dumps({"error": {"code": self.status, "message": "private provider text", "status": "X", "type": "x"}}).encode()
        self.send_response(self.status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module")
def fake_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeProvider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.mark.parametrize("model, status", [
    ("gemini/gemini-flash-lite-latest", 500), ("gemini/gemini-flash-lite-latest", 503), ("gemini/gemini-flash-lite-latest", 429),
    ("gemini/gemini-flash-lite-latest", 502), ("anthropic/claude-haiku-5-5", 529),      # LiteLLM itself reports these two as 500
])
def test_the_recorded_status_is_the_one_the_provider_sent(monkeypatch, fake_url, model, status):
    real = gateway.litellm.acompletion
    monkeypatch.setattr(_FakeProvider, "status", status)
    monkeypatch.setattr(gateway.litellm, "acompletion", lambda **kw: real(**kw, api_base=fake_url))
    records: list[CallRecord] = []
    token = gateway.call_recorder.set(records)
    try:
        with pytest.raises(LLMError):
            asyncio.run(gateway._call_once(model=model, api_key="fake-key", messages=[{"role": "user", "content": "hi"}],
                                           json_mode=False, temperature=None, thinking=None, max_tokens=10, timeout=10))
    finally:
        gateway.call_recorder.reset(token)
    assert [r.status for r in records] == [status]
    line = records[0].describe()
    assert f"status={status}" in line and "private provider text" not in line and "fake-key" not in line


def test_no_reply_means_no_status():
    assert gateway.http_status(TimeoutError()) is None
    assert gateway.http_status(gateway.litellm.Timeout("slow", "x", "gemini")) is None      # LiteLLM would say 408
