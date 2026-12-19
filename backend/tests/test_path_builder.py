"""
test_path_builder.py - the build_path pipeline end to end with fakes: set cover, educator, vetoes, gaps, failure handling, no network.
"""
import asyncio

import pytest

from app.agents.educator import EducatorResult
from app.db.path_repo import ModuleInput, StepInput
from app.ingestion.ledger import BudgetExceeded
from app.llm.gateway import LLMError
from app.pipeline.path_builder import BuildError, PathDeps, build_path
from app.schemas.mapping import Segment
from app.schemas.path import VideoInfo
from tests.fakes_path import MemoryPathStore


def seg(video, start, end, score, summary=""):
    return Segment(youtube_id=video, start_s=start, end_s=end, score=score, coverage=2.5, depth="intro", clarity=3.0, summary=summary or video)


def step(n, slug, candidates, resolved=True):
    return StepInput(f"id-{slug}", n, slug, slug.title(), "core", f"about {slug}", 20, candidates, resolved)


def module(steps=None):
    return ModuleInput("NLP basics", None, steps if steps is not None else [
        step(1, "tokens", [seg("v1", 60, 240, 0.8, "tokens in v1"), seg("v2", 0, 120, 0.6)]),
        step(2, "embeddings", [seg("v1", 100, 260, 0.7, "embeddings in v1"), seg("v3", 0, 600, 0.72)]),
        step(3, "decoding", [], resolved=True)])


class Scripted:
    """An educator that answers from a fixed script and remembers what it was asked."""

    def __init__(self, why=None, vetoes=None, fail=None, rejected=0):
        self.why, self.vetoes, self.fail, self.rejected, self.seen = why or {}, vetoes or {}, fail, rejected, []

    async def __call__(self, profile, module_title, inputs, videos, *, provider, api_key):
        self.seen.append([i.slug for i in inputs])
        if self.fail:
            raise self.fail
        return EducatorResult(why_next=self.why, vetoes=self.vetoes, segments_reviewed=sum(len(i.segments) for i in inputs),
                              vetoes_rejected=self.rejected, model="fake")


def run(store, educator, **kw):
    deps = PathDeps(store=store, provider="gemini", api_key="k", educator=educator)
    return asyncio.run(build_path(deps, roadmap_id="r", user_id="u", module_id="m", **kw))


def test_builds_the_path_with_shared_stretch_follow_up_gap_and_why_next():
    store = MemoryPathStore(module(), {"v1": VideoInfo(youtube_id="v1", title="Tokenizer", channel_title="C")})
    educator = Scripted(why={"tokens": "Start here.", "embeddings": "Builds on tokens.", "decoding": "Uses both."})
    counts = run(store, educator)
    tokens, emb, dec = store.saved["id-tokens"], store.saved["id-embeddings"], store.saved["id-decoding"]
    assert [s.role for s in tokens.chosen] == ["primary", "follow_up"] and tokens.chosen[0].shared_with == ["embeddings"]
    assert emb.chosen[0].ref == tokens.chosen[0].ref and emb.chosen[0].summary == "embeddings in v1"
    assert dec.gap and dec.chosen == [] and not tokens.gap
    assert (tokens.why_next, emb.why_next, dec.why_next) == ("Start here.", "Builds on tokens.", "Uses both.")
    assert educator.seen == [["tokens", "embeddings", "decoding"]]                    # the order is the stored order
    assert counts["steps"] == 3 and counts["gaps"] == 1 and counts["shared_stretches"] == 1 and counts["follow_ups"] == 1
    assert counts["why_next_written"] == 3 and counts["educator_vetoes"] == 0 and counts["educator_veto_rate_percent"] == 0


def test_a_valid_veto_replaces_the_segment_is_stored_with_its_reason_and_the_rate_is_counted():
    store = MemoryPathStore(module([step(1, "tokens", [seg("v1", 0, 120, 0.9), seg("v2", 0, 120, 0.7)])]))
    educator = Scripted(vetoes={"tokens": ("v1:0-120", "about something else")})
    counts = run(store, educator)
    saved = store.saved["id-tokens"].chosen
    assert [(s.youtube_id, s.role, s.veto_reason) for s in saved] == [("v2", "primary", ""), ("v1", "primary", "about something else")]
    assert counts["educator_vetoes"] == 1 and counts["educator_segments_reviewed"] == 2 and counts["educator_veto_rate_percent"] == 50


def test_vetoing_the_only_segment_leaves_a_gap_that_keeps_the_reason():
    store = MemoryPathStore(module([step(1, "tokens", [seg("v1", 0, 120, 0.9)])]))
    run(store, Scripted(vetoes={"tokens": ("v1:0-120", "wrong concept")}))
    saved = store.saved["id-tokens"]
    assert saved.gap and [s.veto_reason for s in saved.chosen] == ["wrong concept"]


def test_a_veto_on_a_shared_stretch_updates_the_other_concepts_sharing_note():
    store = MemoryPathStore(module())
    run(store, Scripted(vetoes={"embeddings": ("v1:60-240", "does not teach embeddings")}))
    tokens = store.saved["id-tokens"].chosen[0]
    assert tokens.shared_with == []                              # embeddings no longer shows that stretch


def test_rejected_vetoes_are_counted_and_change_nothing():
    store = MemoryPathStore(module([step(1, "tokens", [seg("v1", 0, 120, 0.9)])]))
    counts = run(store, Scripted(rejected=2))
    assert counts["educator_vetoes_rejected"] == 2 and store.saved["id-tokens"].chosen[0].youtube_id == "v1"


@pytest.mark.parametrize("error", [LLMError("busy", "overloaded"), ValueError("bad json")])
def test_if_the_educator_fails_the_path_is_still_saved_without_lines(error):
    store = MemoryPathStore(module())
    counts = run(store, Scripted(fail=error))
    assert counts["educator_failed"] == 1 and counts["why_next_written"] == 0
    assert store.saved["id-tokens"].chosen and store.saved["id-tokens"].why_next == ""


def test_building_twice_gives_the_same_result_because_candidates_are_never_overwritten():
    store = MemoryPathStore(module())
    run(store, Scripted(why={"tokens": "x"}))
    first = {k: v.model_copy(deep=True) if hasattr(v, "model_copy") else v for k, v in store.saved.items()}
    run(store, Scripted(why={"tokens": "x"}))
    assert store.saved == first and store.save_calls == 2


def test_an_unresolved_module_or_a_missing_module_is_a_clear_error_and_saves_nothing():
    store = MemoryPathStore(module([step(1, "tokens", [], resolved=False)]))
    with pytest.raises(BuildError) as err:
        run(store, Scripted())
    assert err.value.kind == "not_resolved" and store.save_calls == 0
    with pytest.raises(BuildError) as err:
        run(MemoryPathStore(None), Scripted())
    assert err.value.kind == "not_found"


def test_a_zero_budget_run_refuses_the_educator_loudly_and_saves_nothing(monkeypatch):
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "1")
    store = MemoryPathStore(module())
    educator = Scripted()
    with pytest.raises(BudgetExceeded):
        run(store, educator)
    assert educator.seen == [] and store.save_calls == 0
    monkeypatch.setenv("STUDYGRAPH_ZERO_BUDGET", "supadata")      # credits-only block does not stop the educator
    run(store, educator)
    assert educator.seen


def test_nearby_pieces_are_merged_in_the_saved_path_and_a_veto_promotes_from_merged_ranges():
    pieces = [seg("v1", 0, 100, 0.9, "best"), seg("v1", 200, 300, 0.7, "near"), seg("v2", 0, 300, 0.6, "other video")]
    store = MemoryPathStore(module([step(1, "tokens", pieces)]))
    run(store, Scripted())
    saved = store.saved["id-tokens"].chosen
    assert [(s.ref, s.role) for s in saved] == [("v1:0-300", "primary"), ("v2:0-300", "follow_up")] and saved[0].score == 0.9
    run(store, Scripted(vetoes={"tokens": ("v1:0-300", "off topic")}))
    after = store.saved["id-tokens"].chosen
    assert [(s.ref, s.role, bool(s.veto_reason)) for s in after] == [("v2:0-300", "primary", False), ("v1:0-300", "primary", True)]


# ---------------------------------------------------------------- fallback items (article / note) survive a rebuild

from app.db.path_repo import split_stored
from app.schemas.fallback import FallbackItem


def test_a_step_with_only_fallback_items_stays_a_gap_and_keeps_them():
    article = FallbackItem(kind="article", title="HNSW guide", url="https://blog.example/hnsw", summary="Our summary.")
    steps = [step(1, "tokens", [seg("v1", 60, 240, 0.8)]), step(2, "decoding", [])]
    steps[1].fallback = [article]
    store = MemoryPathStore(module(steps))
    asyncio.run(build_path(PathDeps(store, "gemini", "k", educator=Scripted()), roadmap_id="r", user_id="u", module_id="m"))
    assert store.saved["id-decoding"].gap is True and store.saved["id-decoding"].fallback == [article]
    assert store.saved["id-tokens"].fallback == [] and store.saved["id-tokens"].gap is False


def test_fallback_is_dropped_once_a_real_video_segment_exists():
    steps = [step(1, "tokens", [seg("v1", 60, 240, 0.8)])]
    steps[0].fallback = [FallbackItem(kind="note", title="Written by StudyGraph", summary="note", source="studygraph")]
    store = MemoryPathStore(module(steps))
    asyncio.run(build_path(PathDeps(store, "gemini", "k", educator=Scripted()), roadmap_id="r", user_id="u", module_id="m"))
    assert store.saved["id-tokens"].fallback == [] and store.saved["id-tokens"].gap is False


def test_stored_items_are_split_by_kind_and_old_rows_without_a_kind_are_videos():
    raw = [{"youtube_id": "v1", "start_s": 0, "end_s": 60, "score": 0.5, "coverage": 2, "depth": "intro", "clarity": 2},
           {"kind": "article", "title": "T", "url": "https://x.example", "summary": "s"},
           {"kind": "note", "title": "Written by StudyGraph", "summary": "n", "source": "studygraph"}]
    videos, fallback = split_stored(raw)
    assert [v["youtube_id"] for v in videos] == ["v1"] and [f.kind for f in fallback] == ["article", "note"]


# ---------------------------------------------------------------- title similarity: the dedicated video wins a tie

import math
import re


class OverlapEmbedder:
    """Bag-of-words vectors: cosine = shared words / sqrt(len a * len b). Predictable, unlike the random FakeEmbedder."""
    dimensions = 0

    async def embed(self, texts):
        words = [set(re.findall(r"[a-z']+", t.lower())) for t in texts]
        vocab = sorted(set().union(*words))
        out = []
        for w in words:
            vec = [1.0 if v in w else 0.0 for v in vocab]
            norm = math.sqrt(sum(vec)) or 1.0
            out.append([x / norm for x in vec])
        return out


def test_the_builder_compares_video_titles_with_the_concept_so_a_dedicated_video_wins_a_tie():
    ibm, karpathy = seg("ibm", 76, 165, 0.90, "tokens in ibm"), seg("karpathy", 0, 243, 0.89, "tokens in karpathy")
    one = StepInput("id-tok", 1, "tok", "GPT Tokenizer and subword tokenization", "foundation", "how text becomes tokens", 25, [ibm, karpathy], True)
    videos = {"ibm": VideoInfo(youtube_id="ibm", title="What Is LLM Inference? How AI Models Generate Responses"),
              "karpathy": VideoInfo(youtube_id="karpathy", title="Let's build the GPT Tokenizer")}
    store = MemoryPathStore(ModuleInput("NLP", None, [one]), videos)
    asyncio.run(build_path(PathDeps(store, "gemini", "k", educator=Scripted(), embedder=OverlapEmbedder()), roadmap_id="r", user_id="u", module_id="m"))
    assert store.saved["id-tok"].chosen[0].youtube_id == "karpathy"


def test_without_an_embedder_the_builder_still_works_and_falls_back_to_efficiency():
    ibm, karpathy = seg("ibm", 76, 165, 0.90, "a"), seg("karpathy", 0, 243, 0.89, "b")
    one = StepInput("id-tok", 1, "tok", "GPT Tokenizer", "foundation", "tokens", 25, [ibm, karpathy], True)
    store = MemoryPathStore(ModuleInput("NLP", None, [one]), {"ibm": VideoInfo(youtube_id="ibm", title="x"), "karpathy": VideoInfo(youtube_id="karpathy", title="Let's build the GPT Tokenizer")})
    asyncio.run(build_path(PathDeps(store, "gemini", "k", educator=Scripted()), roadmap_id="r", user_id="u", module_id="m"))
    assert store.saved["id-tok"].chosen[0].youtube_id == "ibm"


def test_a_failing_embedder_does_not_break_the_path():
    class Broken:
        dimensions = 384

        async def embed(self, texts):
            raise RuntimeError("model missing")

    one = StepInput("id-tok", 1, "tok", "GPT Tokenizer", "foundation", "tokens", 25, [seg("ibm", 0, 90, 0.9)], True)
    store = MemoryPathStore(ModuleInput("NLP", None, [one]), {"ibm": VideoInfo(youtube_id="ibm", title="x")})
    counts = asyncio.run(build_path(PathDeps(store, "gemini", "k", educator=Scripted(), embedder=Broken()), roadmap_id="r", user_id="u", module_id="m"))
    assert store.saved["id-tok"].chosen and counts["title_similarity_failed"] == 1
