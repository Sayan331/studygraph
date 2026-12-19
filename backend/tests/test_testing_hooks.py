"""
test_testing_hooks.py - the failure-injection switch used for live retry tests (app/testing_hooks.py).

Plus the end-to-end story with fakes: a module that keeps failing makes build_graph raise
PartialGraphError with the other modules kept, and a later build_graph(resume=...) finishes it.
"""
import asyncio

import pytest

from app import testing_hooks
from app.agents import architect
from app.agents.architect import PartialGraphError, build_graph
from app.llm.gateway import LLMError
from app.schemas.graph import ConceptDetail, ConceptOutline, Module, OutlineConcept


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    testing_hooks._failures_so_far.clear()
    monkeypatch.delenv("STUDYGRAPH_TEST_FAIL_MODULE", raising=False)


def test_does_nothing_without_the_variable():
    testing_hooks.maybe_fail_module(1)


def test_fails_only_the_chosen_module_and_only_the_given_number_of_times(monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_TEST_FAIL_MODULE", "2:2")
    testing_hooks.maybe_fail_module(1)
    for _ in range(2):
        with pytest.raises(LLMError) as info:
            testing_hooks.maybe_fail_module(2)
        assert info.value.kind == "unavailable"
    testing_hooks.maybe_fail_module(2)          # the third call works


def test_bad_value_is_ignored(monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_TEST_FAIL_MODULE", "nonsense")
    testing_hooks.maybe_fail_module(1)


def test_failing_module_then_resume_builds_only_that_module(monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_TEST_FAIL_MODULE", "2:2")
    outline = ConceptOutline(
        modules=[Module(slug=s, title=s.upper()) for s in "abc"],
        concepts=[OutlineConcept(slug=f"c-{s}", title=s, module=s, level="core", summary="x", est_minutes=30) for s in "abc"],
    )
    asked: list[str] = []

    async def fake_outline(context, low, high, settings):
        return outline, []

    original = architect._module_details

    async def spy_details(module, outline_, context, settings):
        # the real _module_details calls the hook first; replace only the LLM part after it
        testing_hooks.maybe_fail_module(outline_.modules.index(module) + 1)
        asked.append(module.slug)
        return {f"c-{module.slug}": ConceptDetail(slug=f"c-{module.slug}", description="d", why_it_matters="w",
                                                  relates_to_summary="r")}, []

    monkeypatch.setattr(architect, "_context", lambda *a: "ctx")
    monkeypatch.setattr(architect, "concept_range", lambda p: (1, 5))
    monkeypatch.setattr(architect, "_outline", fake_outline)
    monkeypatch.setattr(architect, "_module_details", spy_details)

    def run(**extra):
        return asyncio.run(build_graph(None, None, None, provider="gemini", api_key="k", **extra))

    with pytest.raises(PartialGraphError) as info:
        run()
    assert info.value.missing_modules == ["B"] and set(info.value.progress.details) == {"c-a", "c-c"}
    asked.clear()
    graph = run(resume=info.value.progress).value                # hook is used up: module b now works
    assert asked == ["b"] and len(graph.concepts) == 3
