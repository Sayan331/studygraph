"""
test_details_tier.py - which tier writes module details comes from models.yaml.

No network: the outline and details steps are replaced by fakes that record their settings.
"""
import asyncio

import pytest

from app.agents import architect
from app.agents.architect import build_graph
from app.llm import gateway
from app.schemas.graph import ConceptDetail, ConceptOutline, Module, OutlineConcept


def test_real_config_gemini_cheap_anthropic_strong():
    assert gateway.details_tier_for("gemini") == "cheap"
    assert gateway.details_tier_for("anthropic") == "strong"


def test_missing_key_or_provider_or_bad_value_defaults_to_strong(monkeypatch):
    monkeypatch.setattr(gateway, "load_models", lambda: {
        "a": {"cheap": "x", "strong": "y"}, "b": {"details_tier": "medium"}})
    assert gateway.details_tier_for("a") == "strong"
    assert gateway.details_tier_for("b") == "strong"
    assert gateway.details_tier_for("unknown") == "strong"


@pytest.fixture
def seen(monkeypatch):
    rec = {"outline": None, "details": []}
    outline = ConceptOutline(
        modules=[Module(slug="a", title="A")],
        concepts=[OutlineConcept(slug="c-a", title="a", module="a", level="core", summary="x", est_minutes=30)],
    )

    async def fake_outline(context, low, high, settings):
        rec["outline"] = settings
        return outline, []

    async def fake_details(module, outline, context, settings):
        rec["details"].append(settings)
        return {"c-a": ConceptDetail(slug="c-a", description="d", why_it_matters="w", relates_to_summary="r")}, []

    monkeypatch.setattr(architect, "_context", lambda *a: "ctx")
    monkeypatch.setattr(architect, "concept_range", lambda p: (1, 5))
    monkeypatch.setattr(architect, "_outline", fake_outline)
    monkeypatch.setattr(architect, "_module_details", fake_details)
    return rec


def _build(provider, **extra):
    return asyncio.run(build_graph(None, None, None, provider=provider, api_key="k", **extra))


def test_gemini_details_cheap_outline_strong_and_fallback_stays_on(seen):
    _build("gemini")
    assert seen["outline"]["tier"] == "strong"
    assert seen["details"][0]["tier"] == "cheap"
    assert seen["details"][0]["max_tokens"] == 12000
    assert seen["outline"]["fallback_to_cheap"] is True and seen["details"][0]["fallback_to_cheap"] is True


def test_anthropic_details_strong(seen):
    _build("anthropic")
    assert seen["details"][0]["tier"] == "strong"


def test_explicit_details_tier_overrides_the_config(seen):
    _build("gemini", details_tier="strong")
    assert seen["details"][0]["tier"] == "strong"


def test_educator_tier_real_config_and_defaults(monkeypatch):
    assert gateway.educator_tier_for("gemini") == "cheap"
    assert gateway.educator_tier_for("anthropic") == "strong"
    monkeypatch.setattr(gateway, "load_models", lambda: {"a": {"cheap": "x", "strong": "y"}, "b": {"educator_tier": "medium"},
                                                          "c": {"details_tier": "cheap"}})
    assert gateway.educator_tier_for("a") == "strong" and gateway.educator_tier_for("b") == "strong"
    assert gateway.educator_tier_for("c") == "strong"          # independent of details_tier
    assert gateway.educator_tier_for("unknown") == "strong"
