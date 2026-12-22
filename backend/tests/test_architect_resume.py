"""
test_architect_resume.py - finished modules must survive a failure and be reused on resume.

No network: `_outline` and `_module_details` are replaced by fakes. Three one-concept modules;
module "b" can be made to fail.
"""
import asyncio

import pytest

from app.agents import architect
from app.agents.architect import ArchitectProgress, PartialGraphError, build_graph
from app.llm.gateway import LLMError
from app.schemas.graph import ConceptDetail, ConceptOutline, Module, OutlineConcept


def _outline() -> ConceptOutline:
    return ConceptOutline(
        modules=[Module(slug=s, title=s.upper()) for s in "abc"],
        concepts=[
            OutlineConcept(slug=f"c-{s}", title=s, module=s, level="core", summary="x", est_minutes=30)
            for s in "abc"
        ],
    )


def _detail(slug: str) -> ConceptDetail:
    return ConceptDetail(slug=slug, description="d", why_it_matters="w", relates_to_summary="r")


@pytest.fixture
def fakes(monkeypatch):
    """Patch the LLM steps; `state` records calls and which modules should fail (and how)."""
    state = {"calls": [], "fail": {}}

    async def fake_outline(context, low, high, settings):
        return _outline(), []

    async def fake_details(module, outline, context, settings):
        state["calls"].append(module.slug)
        if module.slug in state["fail"]:
            raise LLMError("boom", state["fail"][module.slug])
        return {f"c-{module.slug}": _detail(f"c-{module.slug}")}, []

    monkeypatch.setattr(architect, "_context", lambda *a: "ctx")
    monkeypatch.setattr(architect, "concept_range", lambda p: (1, 5))
    monkeypatch.setattr(architect, "_outline", fake_outline)
    monkeypatch.setattr(architect, "_module_details", fake_details)
    return state


def _build(**extra):
    return asyncio.run(build_graph(None, None, None, provider="gemini", api_key="k", **extra))


def test_failed_module_keeps_finished_ones_and_resume_redoes_only_it(fakes):
    fakes["fail"] = {"b": "unavailable"}
    with pytest.raises(PartialGraphError) as info:
        _build()
    err = info.value
    assert err.missing_modules == ["B"] and err.kind == "unavailable"
    assert set(err.progress.details) == {"c-a", "c-c"}
    assert fakes["calls"].count("b") == 2          # once in parallel, once alone

    fakes["calls"].clear()
    fakes["fail"] = {}
    # progress survives a JSON round trip (that is how the try-script saves it between runs)
    saved = ArchitectProgress.model_validate_json(err.progress.model_dump_json())
    graph = _build(resume=saved).value
    assert fakes["calls"] == ["b"]
    assert [c.slug for c in graph.concepts] == ["c-a", "c-b", "c-c"]


def test_quota_exhausted_skips_the_solo_retry_calls(fakes):
    fakes["fail"] = {"b": "quota_exhausted", "c": "quota_exhausted"}
    with pytest.raises(PartialGraphError) as info:
        _build()
    assert info.value.kind == "quota_exhausted"
    assert sorted(fakes["calls"]) == ["a", "b", "c"]   # no second round of calls
    assert set(info.value.progress.details) == {"c-a"}


def test_allow_fallback_defaults_to_true_everywhere(monkeypatch):
    """Normal app behaviour keeps the cheap fallback; only the A/B script turns it off."""
    import inspect

    for fn in (architect.build_graph, architect.build_outline):
        assert inspect.signature(fn).parameters["allow_fallback"].default is True

    seen = []

    async def spy_outline(context, low, high, settings):
        seen.append(settings["fallback_to_cheap"])
        return _outline(), []

    async def fake_details(module, outline, context, settings):
        seen.append(settings["fallback_to_cheap"])
        return {f"c-{module.slug}": _detail(f"c-{module.slug}")}, []

    monkeypatch.setattr(architect, "_context", lambda *a: "ctx")
    monkeypatch.setattr(architect, "concept_range", lambda p: (1, 5))
    monkeypatch.setattr(architect, "_outline", spy_outline)
    monkeypatch.setattr(architect, "_module_details", fake_details)

    asyncio.run(build_graph(None, None, None, provider="gemini", api_key="k"))
    asyncio.run(architect.build_outline(None, None, None, provider="gemini", api_key="k"))
    assert seen and all(seen)                       # default: fallback on, in every step

    seen.clear()
    asyncio.run(build_graph(None, None, None, provider="gemini", api_key="k", allow_fallback=False))
    assert seen and not any(seen)                   # only an explicit False turns it off


def test_each_module_is_told_the_study_order_that_code_computed(monkeypatch):
    """Listed order and study order differ here: "Second" is listed first but has the lower market weight."""
    from app.schemas.graph import ModuleDetails

    outline = ConceptOutline(
        modules=[Module(slug="a", title="A")],
        concepts=[
            OutlineConcept(slug=slug, title=title, module="a", level="core", summary="x", est_minutes=30, market_weight=weight)
            for slug, title, weight in (("two", "Second", 0.2), ("one", "First", 0.9))
        ],
    )
    sent = []

    async def fake_generate(schema, *, user, **settings):
        sent.append(user)
        return type("Result", (), {"value": ModuleDetails(concepts=[_detail("two"), _detail("one")]), "calls": []})()

    monkeypatch.setattr(architect, "generate_structured", fake_generate)
    asyncio.run(architect._module_details(outline.modules[0], outline, "ctx", {}))

    assert architect.study_order(outline) == ["one", "two"]
    assert "<study_order>\n1. First\n2. Second\n</study_order>" in sent[0]
