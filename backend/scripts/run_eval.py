"""
run_eval.py - measures a finished roadmap. It only READS the database (read-only transaction) and uses the local embedding model:
no LLM, transcript or search call is made, so it costs nothing and cannot touch a quota. Roadmaps are built on the site beforehand.

Why this file exists: the claims about the product (concept recall, coverage, watch time saved) need numbers anybody can re-check.

Run from backend/ (the roadmap id is the one in the site's address):
    python -m scripts.run_eval match    --gold rag --roadmap ID     writes a review file: which generated concept matches each gold one
    python -m scripts.run_eval recall   --gold rag --roadmap ID     core recall (headline) and full recall from your verdicts
    python -m scripts.run_eval metrics  --roadmap ID                study-order violations, coverage, watch time, cost and time
    python -m scripts.run_eval segments --roadmap ID                writes 20 segments for you to watch and rate
    python -m scripts.run_eval ratings  --roadmap ID                summary of your ratings
Gold lists: evals/gold/<name>.json (format in evals/gold/README.md). Output: evals/results/. A review file is never overwritten without --overwrite.
"""
import argparse
import asyncio
import csv
import io
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from app.db.path_repo import split_stored
from app.db.session import engine
from app.ingestion.embedder import FastEmbedder
from scripts import eval_core as core

ROOT = Path(__file__).resolve().parents[2]
GOLD_DIR = ROOT / "evals" / "gold"
RESULTS_DIR = ROOT / "evals" / "results"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def load_roadmap(roadmap_id: str) -> dict:
    """Everything the measurements need, in one read-only transaction. No transcript text is selected."""
    p = {"r": roadmap_id}
    async with engine.connect() as conn:
        await conn.execute(text("set transaction read only"))

        async def rows(sql: str, params: dict = p):
            return (await conn.execute(text(sql), params)).mappings().all()

        head = await rows("select title from roadmaps where id = cast(:r as uuid)")
        if not head:
            raise SystemExit("No roadmap with that id.")
        concepts = await rows("select slug, title, description, key_terms from concepts where roadmap_id = cast(:r as uuid) order by slug")
        edges = await rows("""select s.slug as first, t.slug as after from concept_edges e join concepts s on s.id = e.source_id
                              join concepts t on t.id = e.target_id where e.roadmap_id = cast(:r as uuid) and e.kind = 'prerequisite'""")
        steps = await rows("""select p.position, (p.built_at is not null) as built, p.chosen_segments, p.segments, c.slug, c.title
                              from path_steps p join concepts c on c.id = p.concept_id where p.roadmap_id = cast(:r as uuid) order by p.position""")
        jobs = await rows("""select kind, status, extract(epoch from updated_at - created_at) as seconds, counts from jobs
                             where roadmap_id = cast(:r as uuid) order by created_at""")
        parsed, relevant = [], set()
        for row in steps:
            shown, fallback = split_stored(_json(row["chosen_segments"]) or [])
            candidates, _ = split_stored(_json(row["segments"]) or [])
            relevant.update(c["youtube_id"] for c in candidates if c["coverage"] >= core.GOOD_COVERAGE)
            parsed.append({"slug": row["slug"], "title": row["title"], "position": row["position"], "built": row["built"],
                           "segments": [s for s in shown if not s.get("veto_reason")], "has_article": any(f.kind == "article" for f in fallback)})
        ids = sorted(relevant | {s["youtube_id"] for step in parsed for s in step["segments"]})
        videos = await rows("select youtube_id, title, coalesce(channel_title, '') as channel, duration_s from resources where youtube_id = any(:ids)",
                            {"ids": ids})
        await conn.rollback()
    return {"title": head[0]["title"], "steps": parsed, "relevant": relevant, "videos": {v["youtube_id"]: dict(v) for v in videos},
            "concepts": [core.Concept(c["slug"], c["title"], c["description"], tuple(c["key_terms"] or ())) for c in concepts],
            "prerequisites": [(e["first"], e["after"]) for e in edges],
            "jobs": [{"kind": j["kind"], "status": j["status"], "seconds": float(j["seconds"] or 0), "counts": _json(j["counts"]) or {}} for j in jobs]}


def load_gold(name: str) -> list[core.Gold]:
    path = GOLD_DIR / f"{name}.json"
    if not path.is_file():
        raise SystemExit(f"Write the gold list first: {path}")
    try:
        return core.parse_gold(json.loads(path.read_text(encoding="utf-8-sig")))
    except (ValueError, AttributeError) as error:
        raise SystemExit(f"{path.name}: {error}") from None


def safe_cell(value):
    """Titles come from a model or from YouTube: a text starting like a spreadsheet formula must stay text."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@") else value


def write_csv(path: Path, rows: list[dict], overwrite: bool) -> None:
    if path.exists() and not overwrite:
        raise SystemExit(f"{path} already exists (it may hold your review). Use --overwrite to replace it.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["empty"])
        writer.writeheader()
        writer.writerows({k: safe_cell(v) for k, v in row.items()} for row in rows)


def read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        raise SystemExit(f"Not found: {path}")
    raw = path.read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("cp1252")                  # Excel saves plain "CSV" this way
    return [{k: (v or "").removeprefix("'") for k, v in row.items() if k} for row in csv.DictReader(io.StringIO(content))]


def save_json(name: str, data: dict) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / name).write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps(data, indent=2))
    print("saved:", RESULTS_DIR / name)


def match_rows(matches: list[core.Match], concepts: list[core.Concept]) -> list[dict]:
    titles = {c.slug: c.title for c in concepts}
    return [{"gold_id": m.gold.id, "gold_name": m.gold.name, "tier": m.gold.tier, "suggested_title": titles.get(m.slug, ""), "suggested_slug": m.slug,
             "method": m.method, "similarity": m.similarity,
             "other_candidates": " | ".join(f"{slug} ({score})" for slug, score in m.alternatives),
             "verdict": "y" if m.method == "exact" else ""} for m in matches]


async def run(args, embedder=None) -> None:
    roadmap_id = str(UUID(args.roadmap))
    data = await load_roadmap(roadmap_id)
    short = roadmap_id[:8]
    if args.command in ("match", "recall"):
        matches_path = RESULTS_DIR / f"{args.gold}-{short}-matches.csv"
        if args.command == "recall":
            result = core.recall(read_csv(matches_path), data["concepts"], load_gold(args.gold))
            save_json(f"{args.gold}-{short}-recall.json", {"roadmap": roadmap_id, "title": data["title"], **result})
            print(f"Core recall {result['core_recall']} ({result['core_matched']}/{result['core_gold']}) | "
                  f"full recall {result['full_recall']} ({result['full_matched']}/{result['full_gold']}) | "
                  f"concepts in the roadmap: {result['concepts_in_roadmap']}" + ("" if result["reviewed"] else " | PROVISIONAL: rows not reviewed"))
            return
        gold, embedder = load_gold(args.gold), embedder or FastEmbedder()
        gold_vectors = await embedder.embed([core.gold_text(g) for g in gold])
        concept_vectors = await embedder.embed([core.concept_text(c) for c in data["concepts"]])
        matches = core.match(gold, data["concepts"], gold_vectors, concept_vectors)
        write_csv(matches_path, match_rows(matches, data["concepts"]), args.overwrite)
        suggested = {m.slug: m.gold.id for m in matches if m.slug}
        write_csv(RESULTS_DIR / f"{args.gold}-{short}-concepts.csv",
                  [{"slug": c.slug, "title": c.title, "description": c.description, "suggested_for": suggested.get(c.slug, "")} for c in data["concepts"]], True)
        by_method = {k: sum(1 for m in matches if m.method == k) for k in ("exact", "similar", "weak", "none")}
        print(f"{len(gold)} gold concepts, {len(data['concepts'])} generated: {by_method}")
        print("Review:", matches_path)
    elif args.command == "metrics":
        positions = {s["slug"]: s["position"] for s in data["steps"]}
        wrong = core.order_violations(positions, data["prerequisites"])
        shown = [s for step in data["steps"] for s in step["segments"]]
        durations = {k: v["duration_s"] for k, v in data["videos"].items()}
        save_json(f"{short}-metrics.json", {
            "roadmap": roadmap_id, "title": data["title"],
            "order": {"prerequisite_edges": len(data["prerequisites"]), "violations": len(wrong), "wrong": wrong},
            "coverage": core.coverage(data["steps"]), "watch_time": core.watch_time(shown, durations, data["relevant"]), "cost": core.cost(data["jobs"])})
    elif args.command == "segments":
        rows = []
        for n, s in enumerate(core.pick_segments(data["steps"], args.count, args.seed), start=1):
            video = data["videos"].get(s["youtube_id"], {})
            start, end = int(s["start_s"]), int(s["end_s"])
            rows.append({"n": n, "concept": s["concept"], "video": video.get("title", ""), "channel": video.get("channel", ""),
                         "watch": f"https://www.youtube.com/watch?v={s['youtube_id']}&t={start}s",
                         "from": f"{start // 60}:{start % 60:02d}", "to": f"{end // 60}:{end % 60:02d}", "rating": "", "comment": ""})
        path = RESULTS_DIR / f"{short}-ratings.csv"
        write_csv(path, rows, args.overwrite)
        print(f"{len(rows)} segments (asked for {args.count}).\nRate each 0-3 in the 'rating' column: {path}")
    else:
        save_json(f"{short}-ratings.json", {"roadmap": roadmap_id, **core.ratings_summary(read_csv(RESULTS_DIR / f"{short}-ratings.csv"))})


def parse_args(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Measure a finished roadmap (read-only, free).")
    parser.add_argument("command", choices=["match", "recall", "metrics", "segments", "ratings"])
    parser.add_argument("--roadmap", required=True, help="roadmap id")
    parser.add_argument("--gold", help="name of the gold list, e.g. rag (match and recall)")
    parser.add_argument("--count", type=int, default=20, help="segments to rate")
    parser.add_argument("--seed", type=int, default=1, help="same seed, same segments")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing review file")
    args = parser.parse_args(argv)
    if args.command in ("match", "recall") and not args.gold:
        parser.error("--gold is needed for match and recall")
    return args


async def main() -> None:
    args = parse_args()
    try:
        await run(args)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
