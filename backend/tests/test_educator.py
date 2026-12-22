"""
test_educator.py - the educator's input is built from summaries only and its answer is validated by code (no network).
"""
import asyncio

from app.agents import educator
from app.agents.educator import EducatorInput, build_user_message, keep_whole_sentences, reconcile, run_educator
from app.limits import PathLimits, get_limits
from app.schemas.path import EducatorBatch, EducatorStep, PathSegment, VideoInfo

LIM = PathLimits(follow_up_max_minutes=8, follow_ups_per_concept=1, merge_gap_minutes=3, score_tie_margin=0.05, min_overlap_seconds=30, max_vetoes_per_concept=1, why_next_max_chars=60)


def ps(ref, role="primary", summary="Explains tokens."):
    return PathSegment(youtube_id=ref.split(":")[0], start_s=0, end_s=120, score=0.8, coverage=2.5, depth="intro", clarity=3.0,
                       summary=summary, ref=ref, role=role)


def steps():
    return [EducatorInput("a", "Tokens", "foundation", "text to ids", 20, [ps("v1:0-120"), ps("v2:0-120", "follow_up")], False),
            EducatorInput("b", "Embeddings", "core", "vectors", 30, [], True)]


def batch(*items):
    return EducatorBatch(steps=[EducatorStep(**i) for i in items])


def test_the_prompt_input_has_titles_summaries_and_refs_but_no_transcript_field():
    msg = build_user_message(None, "NLP basics", steps(), {"v1": VideoInfo(youtube_id="v1", title="Tokenizer talk", channel_title="Chan")})
    assert 'ref="v1:0-120"' in msg and "Tokenizer talk (Chan)" in msg and "Explains tokens." in msg and "<gap/>" in msg
    assert 'slug="a"' in msg and msg.index('slug="a"') < msg.index('slug="b"')                # the fixed order is kept


def test_a_long_line_keeps_only_its_whole_sentences():
    two = "Now that text is tokens, we turn each one into a vector. " + "Then " + "word " * 40 + "ends."
    out = reconcile(steps(), batch({"slug": "a", "why_next": two}, {"slug": "b", "why_next": "Builds on tokens."}), LIM)
    assert out.why_next == {"a": "Now that text is tokens, we turn each one into a vector.", "b": "Builds on tokens."}


def test_a_single_sentence_over_the_limit_is_left_out_and_never_cut():
    out = reconcile(steps(), batch({"slug": "a", "why_next": "word " * 40}, {"slug": "b", "why_next": "Builds on tokens."}), LIM)
    assert out.why_next == {"b": "Builds on tokens."}


def test_a_dot_inside_a_sentence_is_not_taken_as_its_end():
    line = "Ranking with scores, e.g. BM25 at version 1.5 of the index, comes before the vector search that follows it."
    assert keep_whole_sentences(line, 60) == ""
    assert keep_whole_sentences("Is it ranked? " + line, 60) == "Is it ranked?"


def test_a_200_to_300_character_line_is_shown_whole():
    limit = get_limits().path.why_next_max_chars
    assert limit == 300
    line = "With tokens and vectors understood, " + "this step builds on both of them " * 7 + "before retrieval."
    assert 200 < len(line) <= limit and keep_whole_sentences(line, limit) == line


def test_unknown_slugs_and_duplicates_are_ignored_and_missing_steps_get_no_line():
    out = reconcile(steps(), batch({"slug": "zzz", "why_next": "x"}, {"slug": "a", "why_next": "first"}, {"slug": "a", "why_next": "second"}), LIM)
    assert out.why_next == {"a": "first"}


def test_a_veto_must_name_that_concepts_own_segment_and_give_a_reason():
    out = reconcile(steps(), batch(
        {"slug": "a", "why_next": "ok", "veto_ref": "v2:0-120", "veto_reason": "repeats the first"},
        {"slug": "b", "why_next": "ok", "veto_ref": "v9:0-1", "veto_reason": "not shown"}), LIM)
    assert out.vetoes == {"a": ("v2:0-120", "repeats the first")} and out.vetoes_rejected == 1
    out = reconcile(steps(), batch({"slug": "a", "why_next": "ok", "veto_ref": "v1:0-120", "veto_reason": "  "}), LIM)
    assert out.vetoes == {} and out.vetoes_rejected == 1                                    # no reason: not applied


def test_vetoes_can_be_switched_off_in_config():
    out = reconcile(steps(), batch({"slug": "a", "why_next": "ok", "veto_ref": "v1:0-120", "veto_reason": "bad"}),
                    LIM.model_copy(update={"max_vetoes_per_concept": 0}))
    assert out.vetoes == {} and out.vetoes_rejected == 1


def test_veto_rate_is_vetoes_over_segments_reviewed():
    out = reconcile(steps(), batch({"slug": "a", "why_next": "ok", "veto_ref": "v2:0-120", "veto_reason": "dup"}), LIM)
    assert out.segments_reviewed == 2 and out.veto_rate == 0.5
    assert reconcile([], batch(), LIM).veto_rate == 0.0


def test_run_educator_uses_the_providers_educator_tier(monkeypatch):
    seen = {}

    class Call:
        model = "fake-model"

    class Result:
        value = batch({"slug": "a", "why_next": "Starts here."})
        calls = [Call()]

    async def fake(schema, **kw):
        seen.update(kw)
        return Result()
    monkeypatch.setattr(educator, "generate_structured", fake)
    out = asyncio.run(run_educator(None, "m", steps(), {}, provider="gemini", api_key="k"))
    assert seen["tier"] == "cheap" and seen["patience"] == "background" and out.why_next == {"a": "Starts here."} and out.model == "fake-model"
    asyncio.run(run_educator(None, "m", steps(), {}, provider="anthropic", api_key="k"))
    assert seen["tier"] == "strong"
