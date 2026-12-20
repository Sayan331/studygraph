"""
accept_embed.py - server acceptance test 1: how fast does the server embed transcripts, and how much memory does that take?

Why this file exists:
- Before relying on a server we measure the real machine instead of trusting its spec sheet. The old free host needed 2 to 3.5 minutes of
  embedding per hour of video. The server is a small one (AWS EC2 t3.small, 2 GB of memory, 2 burstable vCPUs), so memory is the tight resource.
- It spends NOTHING: it reads transcripts that are already saved in the database (`resources.raw_segments`), cuts and embeds
  them in memory, and saves nothing. No credits, no API keys, no writes.
- Shared virtual CPUs can be slowed by neighbours, so it also records CPU "steal" time (the share of time the hypervisor gave our
  CPU to someone else). Run it twice at different times of day (evening and early morning) and judge by the slower run.
- This is a short run, so it shows the BURST speed. Whether the speed drops when the burst credits run out is measured by accept_burst.py.

Run on the server, inside the API container (it needs DATABASE_URL):
    docker compose exec api python -m scripts.accept_embed --label evening
    docker compose exec api python -m scripts.accept_embed --label morning
    docker compose exec api python -m scripts.accept_embed --compare scripts/output/accept_embed_evening.json scripts/output/accept_embed_morning.json

Pass marks (the constants below): peak memory of this process under 800 MB with the model loaded (the API peaked near 570 MB when measured,
and the whole server has 2 GB), and at most 25 seconds of work per hour of video at burst speed (about 5 times faster than the best case of
the old host, 2 minutes per video-hour).
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

PEAK_MEMORY_LIMIT_MB = 800
SECONDS_PER_VIDEO_HOUR_LIMIT = 25.0
OUTPUT_DIR = Path(__file__).resolve().parent / "output"


# ---- pure helpers (unit-tested in tests/test_acceptance_tools.py) ----

def parse_cpu_times(proc_stat: str) -> dict[str, int]:
    """The first line of /proc/stat ('cpu  user nice system idle iowait irq softirq steal ...') as a dict of tick counts."""
    first = proc_stat.splitlines()[0].split()
    if first[0] != "cpu":
        raise ValueError("not a /proc/stat text")
    names = ["user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal"]
    return {name: int(value) for name, value in zip(names, first[1:])}


def steal_percent(before: dict[str, int], after: dict[str, int]) -> float:
    """Share of all CPU time, between two readings, that the hypervisor gave to other virtual machines (0 to 100)."""
    total = sum(after.values()) - sum(before.values())
    if total <= 0:
        return 0.0
    return round(100 * (after.get("steal", 0) - before.get("steal", 0)) / total, 2)


def video_hours(end_times_s: list[float]) -> float:
    """Length of a video in hours = the end of its last caption line."""
    return max(end_times_s, default=0.0) / 3600


def peak_memory_mb() -> float:
    """Highest memory this process has used (Linux VmHWM, falling back to getrusage), in MB."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    import resource                         # Unix only, so imported here: the module must still import on a Windows PC (the tests run there)
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)   # KB on Linux


def evaluate(runs: list[dict]) -> dict:
    """Judge one or more runs by the SLOWER / HEAVIER of them. Each run has seconds_per_video_hour and peak_memory_mb."""
    worst_speed = max(r["seconds_per_video_hour"] for r in runs)
    worst_memory = max(r["peak_memory_mb"] for r in runs)
    return {
        "worst_seconds_per_video_hour": worst_speed,
        "worst_peak_memory_mb": worst_memory,
        "speed_ok": worst_speed <= SECONDS_PER_VIDEO_HOUR_LIMIT,
        "memory_ok": worst_memory < PEAK_MEMORY_LIMIT_MB,
        "passed": worst_speed <= SECONDS_PER_VIDEO_HOUR_LIMIT and worst_memory < PEAK_MEMORY_LIMIT_MB,
    }


# ---- the measurement ----

def read_cpu_times() -> dict[str, int]:
    return parse_cpu_times(Path("/proc/stat").read_text())


async def load_saved_transcripts(videos: int) -> dict:
    """The `videos` longest saved transcripts as {youtube_id: [TranscriptSegment]}. Read-only; exits if the database has none."""
    import app.main  # noqa: F401  - load what the real server holds (FastAPI, litellm, the database engine), so the memory number is honest
    from sqlalchemy import text

    from app.db import resources_repo
    from app.db.session import SessionLocal, engine

    async with SessionLocal() as session:
        rows = (await session.execute(text(
            "select youtube_id from resources where raw_segments is not null order by jsonb_array_length(raw_segments) desc limit :n"),
            {"n": videos})).all()
        loaded = {row[0]: await resources_repo.load_raw(session, row[0]) for row in rows}
    await engine.dispose()
    loaded = {vid: segs for vid, segs in loaded.items() if segs}
    if not loaded:
        raise SystemExit("No saved transcripts in the database to measure with. Resolve one module first.")
    return loaded


async def measure(videos: int, label: str) -> dict:
    from app.ingestion.chunker import chunk_transcript
    from app.ingestion.embedder import FastEmbedder

    loaded = await load_saved_transcripts(videos)

    embedder = FastEmbedder()
    started = time.perf_counter()
    embedder.embed_sync(["warm up"])
    load_seconds = round(time.perf_counter() - started, 1)

    per_video = []
    cpu_before, wall_before = read_cpu_times(), time.perf_counter()
    for youtube_id, segments in loaded.items():
        chunks = chunk_transcript(segments)
        t0 = time.perf_counter()
        embedder.embed_sync([c.text for c in chunks])
        seconds = time.perf_counter() - t0
        hours = video_hours([s.end_s for s in segments])
        per_video.append({"youtube_id": youtube_id, "video_hours": round(hours, 3), "chunks": len(chunks), "embed_seconds": round(seconds, 1),
                          "seconds_per_video_hour": round(seconds / hours, 1) if hours else 0.0})
    wall = time.perf_counter() - wall_before
    steal = steal_percent(cpu_before, read_cpu_times())

    total_hours = sum(v["video_hours"] for v in per_video)
    total_seconds = sum(v["embed_seconds"] for v in per_video)
    return {
        "label": label,
        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
        "model_load_seconds": load_seconds,
        "videos": per_video,
        "total_video_hours": round(total_hours, 3),
        "total_embed_seconds": round(total_seconds, 1),
        "seconds_per_video_hour": round(total_seconds / total_hours, 1) if total_hours else 0.0,
        "wall_seconds": round(wall, 1),
        "cpu_steal_percent": steal,
        "peak_memory_mb": peak_memory_mb(),
    }


def print_verdict(runs: list[dict]) -> int:
    verdict = evaluate(runs)
    print(f"\nWorst speed : {verdict['worst_seconds_per_video_hour']} s per video-hour (limit {SECONDS_PER_VIDEO_HOUR_LIMIT}) -> {'OK' if verdict['speed_ok'] else 'FAIL'}")
    print(f"Worst memory: {verdict['worst_peak_memory_mb']} MB (limit {PEAK_MEMORY_LIMIT_MB}) -> {'OK' if verdict['memory_ok'] else 'FAIL'}")
    print("PASSED" if verdict["passed"] else "FAILED")
    return 0 if verdict["passed"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--label", default="run", help="a name for this run, e.g. evening or morning (goes in the file name)")
    parser.add_argument("--videos", type=int, default=3, help="how many of the longest saved transcripts to use")
    parser.add_argument("--compare", nargs="+", metavar="FILE", help="judge saved result files together (the slower one counts) and exit")
    args = parser.parse_args()

    if args.compare:
        return print_verdict([json.loads(Path(f).read_text(encoding="utf-8")) for f in args.compare])

    result = asyncio.run(measure(args.videos, args.label))
    OUTPUT_DIR.mkdir(exist_ok=True)
    out = OUTPUT_DIR / f"accept_embed_{args.label}.json"
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print(f"\nsaved to {out}")
    return print_verdict([result])


if __name__ == "__main__":
    sys.exit(main())
