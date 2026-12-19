"""
check_educator_veto.py - does the educator veto a clearly irrelevant segment?

SPENDS: exactly ONE cheap-tier LLM call (educator_tier for the provider; Gemini = cheap) with the maintainer's dev key. No database, no Supadata, no YouTube.
Plants one obviously wrong segment (a sourdough baking video under "HNSW graph indexing") next to a good one, plus a control step whose
segments are all relevant, then calls the real `run_educator` and prints what it did. Nothing is saved anywhere.
Run from backend/:  python -m scripts.check_educator_veto
"""
import asyncio

from app.agents.educator import EducatorInput, run_educator
from app.llm import gateway
from app.schemas.path import PathSegment, VideoInfo
from scripts.devkey import get_key


def seg(ref: str, minutes: float, summary: str, role: str = "primary", score: float = 0.82) -> PathSegment:
    return PathSegment(youtube_id=ref.split(":")[0], start_s=0, end_s=minutes * 60, score=score, coverage=2.6, depth="working", clarity=3.0,
                       summary=summary, ref=ref, role=role)  # type: ignore[arg-type]


GOOD = seg("hnswvid:0-300", 5, "Explains how HNSW builds layered proximity graphs and how greedy search descends the layers to find nearest neighbours.")
PLANTED = seg("breadvid:0-240", 4, "Shows how to feed a sourdough starter, shape the dough and bake a crusty loaf; no mention of vectors or search.",
              role="follow_up", score=0.80)
CONTROL = seg("cosvid:0-180", 3, "Defines cosine similarity as the angle between two embedding vectors and compares it with Euclidean distance.")

STEPS = [
    EducatorInput("hnsw", "HNSW Graph Indexing", "core", "graph-based approximate nearest neighbour index", 40, [GOOD, PLANTED], False),
    EducatorInput("cosine", "Cosine Similarity", "foundation", "angle-based similarity between embeddings", 30, [CONTROL], False),
]
VIDEOS = {"hnswvid": VideoInfo(youtube_id="hnswvid", title="HNSW explained: fast vector search", channel_title="Vector Academy"),
          "breadvid": VideoInfo(youtube_id="breadvid", title="Easy sourdough bread for beginners", channel_title="Home Baking"),
          "cosvid": VideoInfo(youtube_id="cosvid", title="Cosine similarity in 3 minutes", channel_title="Vector Academy")}


async def main() -> None:
    records: list = []
    token = gateway.call_recorder.set(records)
    result = await run_educator(None, "Vector search", STEPS, VIDEOS, provider="gemini", api_key=get_key("gemini"))
    gateway.call_recorder.reset(token)
    print("model:", result.model, "| LLM requests:", len(records), "| segments reviewed:", result.segments_reviewed)
    print("vetoes applied:", result.vetoes, "| rejected by code:", result.vetoes_rejected)
    for slug, line in result.why_next.items():
        print(f"why_next[{slug}]: {line}")
    planted_caught = result.vetoes.get("hnsw", ("", ""))[0] == PLANTED.ref
    false_veto = "cosine" in result.vetoes or result.vetoes.get("hnsw", ("", ""))[0] == GOOD.ref
    print("\nPLANTED irrelevant segment vetoed:", planted_caught, "| false veto on a good segment:", false_veto)


asyncio.run(main())
