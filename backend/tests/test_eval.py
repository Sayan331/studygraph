"""
test_eval.py - the evaluation arithmetic and the review files. No database, no network, no model.

Why this file exists: the numbers from scripts/run_eval.py are what gets published, so each one is checked on a small case worked out by hand.
"""
import asyncio
import json

import pytest

from scripts import eval_core as core
from scripts import run_eval

CONCEPTS = [core.Concept("rag.chunking", "Text Chunking", "cut documents"), core.Concept("rag.rag", "Retrieval-Augmented Generation (RAG)"),
            core.Concept("rag.rerank", "Cross-Encoder Re-ranking"), core.Concept("rag.other", "Prompt Caching")]
GOLD = [core.Gold("rag", "RAG"), core.Gold("chunk", "Chunking", ("text chunking",)), core.Gold("rr", "Reranking"), core.Gold("bm25", "BM25")]
# Hand-made vectors: "rr" is close to the re-ranking concept, "bm25" is close to nothing.
GOLD_V = [[1, 0, 0, 0, 0], [0, 1, 0, 0, 0], [0, 0, 1, 0, 0], [0, 0, 0, 0, 1]]
CONCEPT_V = [[0, 1, 0, 0, 0], [1, 0, 0, 0, 0], [0, 0, 0.9, 0.3, 0], [0, 0, 0, 1, 0]]


def seg(video, start, end, coverage=2.0):
    return {"youtube_id": video, "start_s": start, "end_s": end, "coverage": coverage}


def test_bracket_names_and_punctuation_do_not_hide_an_exact_match():
    assert {"rag", "retrieval augmented generation"} <= core.name_variants("Retrieval-Augmented Generation (RAG)")


def test_matching_takes_exact_names_first_then_meaning_and_never_reuses_a_concept():
    matches = {m.gold.id: m for m in core.match(GOLD, CONCEPTS, GOLD_V, CONCEPT_V)}
    assert (matches["rag"].slug, matches["rag"].method) == ("rag.rag", "exact")
    assert (matches["chunk"].slug, matches["chunk"].method) == ("rag.chunking", "exact")
    assert (matches["rr"].slug, matches["rr"].method) == ("rag.rerank", "similar")
    assert (matches["bm25"].slug, matches["bm25"].method) == ("", "none")
    assert len(matches["bm25"].alternatives) == 3


def test_a_weak_similarity_is_suggested_but_not_counted_until_confirmed():
    weak = core.match([core.Gold("x", "Something")], [core.Concept("a", "Else")], [[1, 0]], [[0.7, 0.714]])[0]
    assert weak.method == "weak"
    row = {"gold_id": "x", "suggested_slug": "a", "method": "weak", "verdict": ""}
    gold = [core.Gold("x", "Something")]
    assert core.recall([row], [core.Concept("a", "Else")], gold)["full_matched"] == 0
    assert core.recall([{**row, "verdict": "y"}], [core.Concept("a", "Else")], gold)["full_matched"] == 1


def test_recall_follows_the_verdicts_and_says_when_it_is_only_provisional():
    rows = run_eval.match_rows(core.match(GOLD, CONCEPTS, GOLD_V, CONCEPT_V), CONCEPTS)
    first = core.recall(rows, CONCEPTS, GOLD)
    assert (first["full_matched"], first["full_recall"], first["reviewed"], first["unreviewed_rows"]) == (3, 0.75, False, 2)
    by_id = {r["gold_id"]: r for r in rows}
    by_id["rr"]["verdict"] = "n"
    by_id["bm25"]["verdict"] = "Prompt Caching"                                  # corrected by title
    result = core.recall(rows, CONCEPTS, GOLD)
    assert result["reviewed"] and result["full_matched"] == 3 and result["missed"] == ["rr"]
    assert result["generated_matching_no_gold"] == 1


def test_a_verdict_that_names_no_concept_is_an_error_not_a_silent_miss():
    with pytest.raises(ValueError, match="not a slug or title"):
        core.recall([{"gold_id": "x", "verdict": "Chunkng"}], CONCEPTS, [core.Gold("x", "Chunking")])


def test_one_concept_covering_two_gold_concepts_is_counted_and_reported():
    rows = [{"gold_id": "a", "verdict": "rag.rag"}, {"gold_id": "b", "verdict": "rag.rag"}]
    result = core.recall(rows, CONCEPTS, [core.Gold("a", "A"), core.Gold("b", "B")])
    assert (result["full_matched"], result["full_recall"], result["generated_covering_several_gold"]) == (2, 1.0, 1)
    assert result["generated_matching_no_gold"] == len(CONCEPTS) - 1


def test_core_recall_is_counted_apart_from_full_recall():
    gold = [core.Gold("a", "A"), core.Gold("b", "B"), core.Gold("c", "C", tier="extended"), core.Gold("d", "D", tier="extended"),
            core.Gold("e", "E", tier="extended")]
    rows = [{"gold_id": g.id, "verdict": "rag.rag" if g.id in ("a", "c", "d") else "n"} for g in gold]
    result = core.recall(rows, CONCEPTS, gold)
    assert (result["core_matched"], result["core_gold"], result["core_recall"]) == (1, 2, 0.5)
    assert (result["full_matched"], result["full_gold"], result["full_recall"]) == (3, 5, 0.6)
    assert result["concepts_in_roadmap"] == 4 and list(result)[:3] == ["core_recall", "full_recall", "concepts_in_roadmap"]


@pytest.mark.parametrize("ids, problem", [(["a"], "b: missing"), (["a", "b", "b"], "b: more than one row"), (["a", "b", "z"], "z: not in the gold list")])
def test_the_review_file_must_hold_each_gold_concept_exactly_once(ids, problem):
    rows = [{"gold_id": i, "verdict": "n"} for i in ids]
    with pytest.raises(ValueError, match=problem):
        core.recall(rows, CONCEPTS, [core.Gold("a", "A"), core.Gold("b", "B")])


@pytest.mark.parametrize("name, core_count, extended_count", [("rag", 31, 7), ("ml", 17, 21)])
def test_the_published_gold_lists_load_and_core_means_both_sources(name, core_count, extended_count):
    data = json.loads((run_eval.GOLD_DIR / f"{name}.json").read_text(encoding="utf-8"))
    gold = core.parse_gold(data)
    assert [sum(1 for g in gold if g.tier == t) for t in core.TIERS] == [core_count, extended_count]
    for raw in data["concepts"]:
        sources = {source.split(":")[0] for source in raw["sources"]}
        assert raw["tier"] == ("core" if len(sources) == 2 else "extended"), raw["id"]


def test_the_gold_file_is_checked():
    assert core.parse_gold({"concepts": [{"id": "a", "name": "A", "tier": "extended"}]})[0].tier == "extended"
    with pytest.raises(ValueError, match="used twice"):
        core.parse_gold({"concepts": [{"id": "a", "name": "A", "tier": "core"}, {"id": "a", "name": "B", "tier": "core"}]})
    with pytest.raises(ValueError, match="'tier' must be"):
        core.parse_gold({"concepts": [{"id": "a", "name": "A"}]})
    with pytest.raises(ValueError, match="no concepts"):
        core.parse_gold({})


def test_order_violations():
    positions = {"a": 1, "b": 2, "c": 3}
    assert core.order_violations(positions, [("a", "b"), ("b", "c")]) == []
    assert core.order_violations(positions, [("c", "a"), ("a", "missing")]) == [("c", "a"), ("a", "missing")]


def test_coverage_needs_a_shown_segment_the_judge_scored_two():
    steps = [{"slug": "a", "built": True, "segments": [seg("v", 0, 60)], "has_article": False},
             {"slug": "b", "built": True, "segments": [seg("v", 0, 60, 1.5)], "has_article": True},
             {"slug": "c", "built": False, "segments": [], "has_article": False}]
    assert core.coverage(steps) == {"concepts": 3, "prepared": 2, "with_good_video": 1, "video_coverage": 0.333, "article_only": 1, "neither": 1}


def test_watch_time_counts_a_shared_stretch_once_and_reports_both_baselines():
    segments = [seg("v", 0, 120), seg("v", 60, 180), seg("w", 0, 60), seg("unknown", 0, 60)]
    result = core.watch_time(segments, {"v": 600, "w": 600, "extra": 1200, "unknown": None}, {"v", "extra"})
    assert (result["segment_minutes"], result["full_video_minutes"], result["saved_share"]) == (4.0, 20.0, 0.8)
    assert (result["relevant_videos"], result["all_relevant_minutes"], result["saved_share_vs_all_relevant"]) == (3, 40.0, 0.9)
    assert result["videos_of_unknown_length"] == 1


def test_cost_counts_what_failed_jobs_spent_but_not_their_time():
    jobs = [{"kind": "generate", "status": "failed", "seconds": 20, "counts": {"llm_calls": 5}},
            {"kind": "generate", "status": "done", "seconds": 80, "counts": {"llm_calls": 10, "tokens_out": 100}}]
    result = core.cost(jobs)
    assert (result["llm_calls"], result["tokens_out"], result["seconds_of_done_jobs"], result["jobs_not_done"]) == (15, 100, 80, 1)


def test_the_segment_sample_is_repeatable_and_never_repeats_a_stretch():
    steps = [{"slug": s, "title": s, "segments": [seg("v", i * 100, i * 100 + 50) for i in range(30)]} for s in ("a", "b")]
    picked = core.pick_segments(steps, 20, 1)
    assert picked == core.pick_segments(steps, 20, 1) and len({p["start_s"] for p in picked}) == 20
    assert len(core.pick_segments(steps, 100, 1)) == 30


def test_ratings():
    assert core.ratings_summary([{"rating": "3"}, {"rating": "1"}, {"rating": ""}]) == {"segments": 3, "rated": 2, "mean_rating": 2.0, "share_2_or_more": 0.5}
    with pytest.raises(ValueError):
        core.ratings_summary([{"rating": "4"}])


def test_review_files_are_not_overwritten_and_formula_titles_stay_text(tmp_path):
    path = tmp_path / "m.csv"
    run_eval.write_csv(path, [{"gold_name": "=1+1", "verdict": ""}], overwrite=False)
    assert "'=1+1" in path.read_text(encoding="utf-8-sig")
    assert run_eval.read_csv(path) == [{"gold_name": "=1+1", "verdict": ""}]
    with pytest.raises(SystemExit):
        run_eval.write_csv(path, [{"gold_name": "x", "verdict": ""}], overwrite=False)


def test_match_then_recall_through_the_files(tmp_path, monkeypatch):
    async def fake_load(roadmap_id):
        return {"title": "RAG", "concepts": CONCEPTS}

    class Vectors:
        calls = [GOLD_V, CONCEPT_V]

        async def embed(self, texts):
            return self.calls.pop(0)

    monkeypatch.setattr(run_eval, "load_roadmap", fake_load)
    monkeypatch.setattr(run_eval, "load_gold", lambda name: GOLD)
    monkeypatch.setattr(run_eval, "RESULTS_DIR", tmp_path)
    args = ["--gold", "rag", "--roadmap", "b03300fa-df93-4e8b-ae31-86a673012a23"]
    asyncio.run(run_eval.run(run_eval.parse_args(["match", *args]), Vectors()))
    asyncio.run(run_eval.run(run_eval.parse_args(["recall", *args])))
    assert '"full_matched": 3' in (tmp_path / "rag-b03300fa-recall.json").read_text(encoding="utf-8")

    # The reviewer may give one generated concept to several gold ones: rag.chunking to its own row ('y') and to two more, by slug and by title.
    path = tmp_path / "rag-b03300fa-matches.csv"
    rows = run_eval.read_csv(path)
    for row in rows:
        row["verdict"] = {"rag": "n", "chunk": "y", "rr": "rag.chunking", "bm25": "Text Chunking"}[row["gold_id"]]
    run_eval.write_csv(path, rows, overwrite=True)
    asyncio.run(run_eval.run(run_eval.parse_args(["recall", *args])))
    result = json.loads((tmp_path / "rag-b03300fa-recall.json").read_text(encoding="utf-8"))
    assert (result["full_matched"], result["core_recall"], result["reviewed"], result["generated_covering_several_gold"]) == (3, 0.75, True, 1)


TABLES = {"roadmaps": [{"title": "RAG"}],
          "concepts": [{"slug": "a", "title": "A", "description": "", "key_terms": []}, {"slug": "b", "title": "B", "description": "", "key_terms": []}],
          "concept_edges": [{"source": "a", "target": "b", "kind": "prerequisite"}, {"source": "b", "target": "a", "kind": "alternative_to"}],
          "path_steps": [{"slug": "a", "title": "A", "position": 1, "built_at": "2026-12-22", "segments": [], "chosen_segments": [seg("v", 0, 60)]},
                         {"slug": "b", "title": "B", "position": 2, "built_at": "2026-12-22", "segments": [],
                          "chosen_segments": [{"kind": "article", "title": "t", "url": "u", "domain": "d", "summary": "s"}]}],
          "jobs": [], "resources": [{"youtube_id": "v", "title": "V", "channel": "c", "duration_s": 600}]}


def test_a_snapshot_is_measured_from_the_file_without_the_database_and_is_never_overwritten(tmp_path, monkeypatch):
    roadmap = "b03300fa-df93-4e8b-ae31-86a673012a23"

    async def stored(roadmap_id):
        return TABLES

    async def closed(roadmap_id):
        raise AssertionError("the database was read")

    path = tmp_path / "snap.json"
    monkeypatch.setattr(run_eval, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(run_eval, "fetch_tables", stored)
    asyncio.run(run_eval.run(run_eval.parse_args(["snapshot", "--roadmap", roadmap, "--snapshot", str(path)])))
    with pytest.raises(SystemExit):
        asyncio.run(run_eval.run(run_eval.parse_args(["snapshot", "--roadmap", roadmap, "--snapshot", str(path)])))

    monkeypatch.setattr(run_eval, "fetch_tables", closed)
    asyncio.run(run_eval.run(run_eval.parse_args(["metrics", "--snapshot", str(path)])))
    result = json.loads((tmp_path / "b03300fa-metrics.json").read_text(encoding="utf-8"))
    assert result["order"] == {"prerequisite_edges": 1, "violations": 0, "wrong": []}
    assert (result["coverage"]["with_good_video"], result["coverage"]["article_only"], result["coverage"]["neither"]) == (1, 1, 0)
    assert result["watch_time"]["segment_minutes"] == 1.0
    with pytest.raises(SystemExit):
        asyncio.run(run_eval.run(run_eval.parse_args(["metrics", "--snapshot", str(path), "--roadmap", "95b3e170-6f94-41ab-bd98-c7fd4907548c"])))
