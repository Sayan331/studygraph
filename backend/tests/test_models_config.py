import asyncio
from types import SimpleNamespace

import litellm
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import models as models_api
from app.llm import gateway
from app.settings import get_settings

HINTS = {"cheapest", "low cost", "balanced", "high cost", "most expensive"}
PROVIDERS = ["gemini", "anthropic", "openai"]


def cfg(provider):
    return gateway.load_models()[provider]


def test_all_three_providers_are_configured_with_a_cheap_and_a_strong_default():
    for p in PROVIDERS:
        assert cfg(p)["cheap"].startswith(p + "/") and cfg(p)["strong"].startswith(p + "/")
    for p in ("anthropic", "openai"):
        assert cfg(p)["cheap"] != cfg(p)["strong"]
    assert cfg("gemini")["strong"] == "gemini/gemini-3.6-flash"
    assert cfg("gemini")["strong_new_planner"] == "gemini/gemini-3.5-flash-lite"
    assert cfg("gemini")["cheap"] == "gemini/gemini-3.5-flash-lite"


def test_gemini_helium_is_listed_and_gemini_3_6_flash_stays_selectable():
    allowed = {entry["model"] for entry in cfg("gemini")["allowed"]}
    assert "gemini/gemini-helium" in allowed and "gemini/gemini-3.6-flash" in allowed


@pytest.mark.parametrize("new_planner,strong", [(False, "gemini/gemini-3.6-flash"), (True, "gemini/gemini-3.5-flash-lite")])
def test_the_gemini_strong_default_follows_the_planner_switch(monkeypatch, client, new_planner, strong):
    monkeypatch.setattr(get_settings(), "new_planner", new_planner)
    seen = []

    async def fake(**kw):
        seen.append(kw["model"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")],
                               usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None))
    monkeypatch.setattr(gateway.litellm, "acompletion", fake)
    asyncio.run(gateway.complete(provider="gemini", api_key="k", tier="strong", messages=[{"role": "user", "content": "hi"}]))
    assert seen == [strong]
    assert client.get("/models").json()["providers"]["gemini"]["default_strong"] == strong
    assert gateway.same_model("gemini") is new_planner
    assert gateway.resolve_model("gemini", "cheap") == "gemini/gemini-3.5-flash-lite"
    for other in ("anthropic", "openai"):
        assert gateway.resolve_model(other, "strong") == cfg(other)["strong"]


def test_every_allowed_model_has_a_known_cost_hint_and_the_defaults_are_allowed():
    for p in PROVIDERS:
        allowed = {e["model"]: e for e in cfg(p)["allowed"]}
        assert cfg(p)["cheap"] in allowed and cfg(p)["strong"] in allowed
        assert len(allowed) == len(cfg(p)["allowed"])
        for model, entry in allowed.items():
            assert model.startswith(p + "/") and entry["cost_hint"] in HINTS, (p, model)


def test_the_cheapest_hint_is_on_the_cheap_default_and_the_expensive_one_is_never_a_default():
    for p in PROVIDERS:
        by = {e["model"]: e["cost_hint"] for e in cfg(p)["allowed"]}
        assert by[cfg(p)["cheap"]] == "cheapest"
        assert by[cfg(p)["strong"]] in {"balanced", "high cost"}
        assert "most expensive" in by.values() or p == "gemini"


def test_user_facing_model_text_has_no_internal_references():
    import re
    for p in PROVIDERS:
        for e in cfg(p)["allowed"]:
            for field in ("label", "note"):
                assert not re.search(r"\b[BD]-?\d{2,3}\b", e.get(field, "")), (p, e["model"], field, e.get(field))


def test_claude_opus_is_marked_most_expensive():
    by = {e["model"]: e["cost_hint"] for e in cfg("anthropic")["allowed"]}
    assert by["anthropic/claude-opus-5-5"] == "most expensive" and by["anthropic/claude-haiku-5-5"] == "cheapest"


def test_openai_models_exist_in_the_installed_litellm_model_list():
    known = set(litellm.model_cost)
    for entry in cfg("openai")["allowed"]:
        assert entry["model"].split("/", 1)[1] in known, entry["model"]


def test_openai_is_flagged_not_live_verified_and_the_others_are_not():
    assert cfg("openai").get("live_verified") is False
    assert cfg("gemini").get("live_verified", True) and cfg("anthropic").get("live_verified", True)


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(models_api.router)
    return TestClient(app)


def test_get_models_serves_cost_hints_and_the_verification_flag(client):
    body = client.get("/models").json()["providers"]
    assert set(body) >= set(PROVIDERS)
    for name in PROVIDERS:
        assert all(m["cost_hint"] in HINTS for m in body[name]["models"])
    assert body["openai"]["live_verified"] is False and body["gemini"]["live_verified"] is True


def test_openai_overrides_are_validated_against_openai_models_only():
    ok = models_api.validate_overrides("openai", cfg("openai")["cheap"], cfg("openai")["strong"], "medium")
    assert ok.cheap_model == cfg("openai")["cheap"] and ok.thinking == "medium"
    with pytest.raises(ValueError):
        models_api.validate_overrides("openai", cfg("gemini")["cheap"], None, None)


def test_openai_requests_reach_litellm_with_the_openai_model_the_key_and_reasoning_effort(monkeypatch):
    seen = {}

    async def fake(**kw):
        seen.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")],
                               usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None))
    monkeypatch.setattr(gateway.litellm, "acompletion", fake)
    asyncio.run(gateway.complete(provider="openai", api_key="sk-test", tier="strong", thinking="low", json_mode=True, messages=[{"role": "user", "content": "hi"}]))
    assert seen["model"] == cfg("openai")["strong"] and seen["api_key"] == "sk-test"
    assert seen["reasoning_effort"] == "low" and seen["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize("thinking,expected", [(None, "medium"), ("low", "low"), ("high", "high")])
@pytest.mark.parametrize("max_tokens,expected_max", [(4096, 12096), (60000, 65536)])
def test_gemini_helium_sets_thinking_expands_the_limit_and_omits_unsupported_params(monkeypatch, thinking, expected, max_tokens,
                                                                                    expected_max, helium):
    seen = {}

    async def fake(**kw):
        seen.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")],
                               usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None))
    monkeypatch.setattr(gateway.litellm, "acompletion", fake)
    asyncio.run(gateway.complete(provider="gemini", api_key="k", tier="strong", thinking=thinking, max_tokens=max_tokens,
                                 temperature=0.2, messages=[{"role": "user", "content": "hi"}]))
    assert seen["model"] == cfg("gemini")["strong"] == "gemini/gemini-helium"
    assert seen["reasoning_effort"] == expected and seen["max_tokens"] == expected_max
    assert not {"temperature", "top_p", "top_k", "cached_content", "cache_control"} & seen.keys()


def test_a_saved_gemini_3_6_flash_choice_still_uses_the_old_model(monkeypatch):
    seen = {}
    old = "gemini/gemini-3.6-flash"
    choice = models_api.validate_overrides("gemini", None, old, None)

    async def fake(**kw):
        seen.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")],
                               usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None))
    monkeypatch.setattr(gateway.litellm, "acompletion", fake)
    token = gateway.llm_overrides.set(choice)
    try:
        asyncio.run(gateway.complete(provider="gemini", api_key="k", tier="strong", max_tokens=1234, temperature=0.2,
                                     messages=[{"role": "user", "content": "hi"}]))
    finally:
        gateway.llm_overrides.reset(token)
    assert seen["model"] == old and seen["max_tokens"] == 1234 and seen["temperature"] == 0.2
    assert "reasoning_effort" not in seen


def test_openai_tier_settings_are_valid():
    for key in ("details_tier", "educator_tier", "reviewer_tier"):
        assert cfg("openai").get(key, "strong") in ("cheap", "strong")
    assert gateway.reviewer_tier_for("openai") in ("cheap", "strong")
