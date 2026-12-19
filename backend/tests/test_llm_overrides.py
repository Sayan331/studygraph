"""
test_llm_overrides.py - per-request model and thinking choices.

The user picks, in the browser settings, a cheap model, a strong model and a thinking level from the allow-list in models.yaml. They travel
with the BYOK headers (X-LLM-Model-Cheap, X-LLM-Model-Strong, X-LLM-Thinking). The API layer validates them against the allow-list and puts them
in a context variable; the gateway applies them. No network: `_call_with_retries` is replaced by a recorder.
"""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import models as models_api
from app.llm import gateway
from app.llm.gateway import LLMOverrides, LLMError, LLMResult


class Spy:
    def __init__(self, fail_strong=False):
        self.calls, self.fail_strong = [], fail_strong

    async def __call__(self, *, model, timeout, fallback=False, **call):
        self.calls.append({"model": model, "thinking": call["thinking"], "fallback": fallback})
        if self.fail_strong and not fallback:
            raise LLMError("busy", "unavailable")
        return LLMResult(text="ok", model=model, tokens_in=1, tokens_out=1, seconds=0.1)


def run(**kw):
    base = dict(provider="gemini", api_key="k", messages=[])
    return asyncio.run(gateway.complete(**{**base, **kw}))


@pytest.fixture
def spy(monkeypatch):
    s = Spy()
    monkeypatch.setattr(gateway, "_call_with_retries", s)
    return s


@pytest.fixture
def overrides():
    tokens = []

    def set_(**kw):
        tokens.append(gateway.llm_overrides.set(LLMOverrides(**kw)))
    yield set_
    for t in reversed(tokens):
        gateway.llm_overrides.reset(t)


def test_without_overrides_the_models_yaml_defaults_are_used(spy):
    run(tier="strong")
    run(tier="cheap")
    assert [c["model"] for c in spy.calls] == [gateway.load_models()["gemini"]["strong"], gateway.load_models()["gemini"]["cheap"]]


def test_each_tier_uses_its_own_override(spy, overrides):
    overrides(cheap_model="gemini/cheap-x", strong_model="gemini/strong-x")
    run(tier="strong")
    run(tier="cheap")
    assert [c["model"] for c in spy.calls] == ["gemini/strong-x", "gemini/cheap-x"]


def test_only_the_tier_that_was_overridden_changes(spy, overrides):
    overrides(strong_model="gemini/strong-x")
    run(tier="cheap")
    assert spy.calls[0]["model"] == gateway.load_models()["gemini"]["cheap"]


def test_an_explicit_model_override_argument_still_wins(spy, overrides):
    overrides(strong_model="gemini/strong-x")
    run(tier="strong", model_override="gemini/explicit")
    assert spy.calls[0]["model"] == "gemini/explicit"


def test_strong_to_cheap_fallback_uses_the_cheap_override(monkeypatch, overrides):
    s = Spy(fail_strong=True)
    monkeypatch.setattr(gateway, "_call_with_retries", s)
    overrides(cheap_model="gemini/cheap-x", strong_model="gemini/strong-x")
    result = run(tier="strong", fallback_to_cheap=True)
    assert [c["model"] for c in s.calls] == ["gemini/strong-x", "gemini/cheap-x"] and result.fallback_used


def test_the_thinking_level_replaces_the_agents_level_but_never_switches_thinking_on(spy, overrides):
    overrides(thinking="high")
    run(tier="strong", thinking="medium")        # the agent wanted thinking: the learner's level wins
    run(tier="cheap", thinking=None)             # the agent wanted none (a short judgement): stays off
    assert [c["thinking"] for c in spy.calls] == ["high", None]


def test_default_thinking_changes_nothing(spy, overrides):
    overrides(thinking=None)
    run(tier="strong", thinking="medium")
    assert spy.calls[0]["thinking"] == "medium"


# ---------------------------------------------------------------- the allow-list and GET /models

@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(models_api.router)
    return TestClient(app)


def test_get_models_lists_providers_with_defaults_and_the_allow_list(client):
    body = client.get("/models").json()
    gem = body["providers"]["gemini"]
    cfg = gateway.load_models()["gemini"]
    assert gem["default_cheap"] == cfg["cheap"] and gem["default_strong"] == cfg["strong"]
    ids = [m["id"] for m in gem["models"]]
    assert cfg["cheap"] in ids and cfg["strong"] in ids and len(ids) == len(set(ids))        # defaults are always allowed, no duplicates
    assert body["thinking_levels"] == ["default", "low", "medium", "high"]
    assert all({"id", "label", "thinking"} <= set(m) for m in gem["models"])


def test_every_listed_model_is_a_provider_slash_model_name_of_its_own_provider(client):
    for name, prov in client.get("/models").json()["providers"].items():
        assert all(m["id"].startswith(name + "/") for m in prov["models"])


def test_models_endpoint_needs_no_key_and_leaks_nothing_else(client):
    assert client.get("/models").status_code == 200
    assert "api_key" not in client.get("/models").text.lower()


def test_validate_accepts_listed_models_and_rejects_others():
    cfg = gateway.load_models()["gemini"]
    ok = models_api.validate_overrides("gemini", cheap=cfg["cheap"], strong=cfg["strong"], thinking="low")
    assert ok == LLMOverrides(cheap_model=cfg["cheap"], strong_model=cfg["strong"], thinking="low")
    assert models_api.validate_overrides("gemini", None, None, None) == LLMOverrides()
    assert models_api.validate_overrides("gemini", None, None, "default") == LLMOverrides()
    for bad in [dict(cheap="gemini/evil-model"), dict(strong="anthropic/claude-sonnet-5-5"), dict(thinking="extreme")]:
        with pytest.raises(ValueError):
            models_api.validate_overrides("gemini", **{"cheap": None, "strong": None, "thinking": None, **bad})


# ---------------------------------------------------------------- the dependency: headers -> context variable, seen by a background task

def build_app():
    from fastapi import BackgroundTasks, Header
    from typing import Annotated
    app = FastAPI()
    seen = []

    async def job():
        seen.append(gateway.llm_overrides.get())

    @app.post("/work", dependencies=[__import__("fastapi").Depends(models_api.apply_llm_overrides)])
    async def work(background: BackgroundTasks, x_llm_key: Annotated[str, Header(alias="X-LLM-Key")]):
        background.add_task(job)
        return {"ok": True}
    return app, seen


def test_headers_become_overrides_that_a_background_task_can_see():
    app, seen = build_app()
    cfg = gateway.load_models()["gemini"]
    r = TestClient(app).post("/work", headers={"X-LLM-Key": "k", "X-LLM-Provider": "gemini", "X-LLM-Model-Strong": cfg["strong"], "X-LLM-Thinking": "high"})
    assert r.status_code == 200 and seen == [LLMOverrides(strong_model=cfg["strong"], thinking="high")]


def test_a_model_outside_the_allow_list_is_a_400_and_nothing_runs():
    app, seen = build_app()
    r = TestClient(app).post("/work", headers={"X-LLM-Key": "SECRET-KEY", "X-LLM-Provider": "gemini", "X-LLM-Model-Cheap": "gemini/not-allowed"})
    assert r.status_code == 400 and seen == [] and "SECRET-KEY" not in r.text


def test_no_override_headers_means_no_overrides():
    app, seen = build_app()
    TestClient(app).post("/work", headers={"X-LLM-Key": "k"})
    assert seen == [LLMOverrides()]
