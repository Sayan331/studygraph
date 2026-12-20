"""
accept_burst.py - server acceptance test 2: does the embedding speed drop when the CPU burst credits run out?

Why this file exists:
- The server is a burstable instance (AWS EC2 t3.small, 2 vCPUs). Such a machine may run at full speed only while it has CPU credits,
  and slows to a low baseline when they are used up. A short test (accept_embed.py) would only ever see the fast phase. A prepare job
  can embed many hours of video, so we need to know the SUSTAINED speed too, and how long the fast phase lasts.
- It embeds real saved transcripts (read from the database, nothing is written, no credits are spent) in rounds of 100 chunks for a chosen
  number of minutes, and records the speed of every round, the CPU busy and CPU steal shares, and the memory peak.
- Then it compares the start with the end and looks for the "knee": the first moment the speed fell and stayed down.

Run on the server, inside the API container (it needs DATABASE_URL), for a long time (the default is 40 minutes):
    docker compose exec api python -m scripts.accept_burst --minutes 40 --label burst
A t3.small earns 24 credits an hour (a 20% baseline for each vCPU), keeps at most 576, and spends one credit per vCPU-minute at full load. With
both vCPUs busy the balance falls by about 96 an hour, so a FULL balance lasts about 6 hours and a 40-minute run would never see the slowdown.
Run it soon after the first setup, while the balance is still low, or run it for 7 hours or more (--minutes 420). Open the instance's
Monitoring tab and watch "CPU credit balance" at the same time: the knee in this script's output should line up with the balance reaching zero.
The instance must be in Standard credit mode (in Unlimited mode it would keep full speed and bill the extra). Stop early with Ctrl-C; what
was recorded so far is still judged.

Speed is given as seconds of work per hour of video, like accept_embed.py. Pass marks (the constants below):
- the first rounds (burst speed): at most 25 seconds per video-hour
- the last quarter of the run (sustained speed): at most 60 seconds per video-hour. A module prepare may embed about 8 video-hours;
  at 60 s that is 8 minutes, which leaves room for the LLM calls inside the 15-minute job deadline.
The ratio between the two and the time until the knee are reported, but they do not decide pass or fail.
"""
import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

from scripts import accept_embed

BURST_LIMIT_S_PER_VIDEO_HOUR = 25.0
SUSTAINED_LIMIT_S_PER_VIDEO_HOUR = 60.0
ROUND_CHUNKS = 100
KNEE_FACTOR = 1.5            # a round counts as "slower" when it takes this many times longer than the start
KNEE_ROUNDS = 3              # and the knee is where that holds for this many rounds in a row
START_ROUNDS = 3             # how many opening rounds define the burst speed
OUTPUT_DIR = Path(__file__).resolve().parent / "output"


# ---- pure helpers (unit-tested in tests/test_acceptance_tools.py) ----

def seconds_per_video_hour(round_seconds: float, round_chunks: int, chunks_per_video_hour: float) -> float:
    """Work seconds per hour of video, from the time one round took."""
    return (round_seconds / round_chunks) * chunks_per_video_hour


def find_knee(speeds: list[float], factor: float = KNEE_FACTOR, consecutive: int = KNEE_ROUNDS, start_rounds: int = START_ROUNDS) -> int | None:
    """Index of the first round of the first run of `consecutive` rounds that are all slower than `factor` x the opening speed, or None."""
    if len(speeds) < start_rounds + consecutive:
        return None
    baseline = statistics.median(speeds[:start_rounds])
    for i in range(start_rounds, len(speeds) - consecutive + 1):
        if all(speed > factor * baseline for speed in speeds[i:i + consecutive]):
            return i
    return None


def summarize_rounds(rounds: list[dict]) -> dict:
    """Burst speed (opening rounds), sustained speed (last quarter), their ratio, and when the knee came. Each round has `elapsed_s` and `speed`."""
    if len(rounds) < START_ROUNDS + KNEE_ROUNDS:
        raise ValueError("too few rounds to judge; let it run longer")
    speeds = [r["speed"] for r in rounds]
    burst = statistics.median(speeds[:START_ROUNDS])
    last_quarter = speeds[-max(START_ROUNDS, len(speeds) // 4):]
    sustained = statistics.median(last_quarter)
    knee = find_knee(speeds)
    return {
        "rounds": len(rounds),
        "burst_s_per_video_hour": round(burst, 1),
        "sustained_s_per_video_hour": round(sustained, 1),
        "slowdown_ratio": round(sustained / burst, 2) if burst else 0.0,
        "knee_round": knee,
        "knee_after_minutes": round(rounds[knee]["elapsed_s"] / 60, 1) if knee is not None else None,
    }


def burst_verdict(summary: dict) -> dict:
    burst_ok = summary["burst_s_per_video_hour"] <= BURST_LIMIT_S_PER_VIDEO_HOUR
    sustained_ok = summary["sustained_s_per_video_hour"] <= SUSTAINED_LIMIT_S_PER_VIDEO_HOUR
    return {"burst_ok": burst_ok, "sustained_ok": sustained_ok, "passed": burst_ok and sustained_ok}


# ---- the measurement ----

async def run(minutes: float, videos: int, label: str) -> list[dict]:
    from app.ingestion.chunker import chunk_transcript
    from app.ingestion.embedder import FastEmbedder

    loaded = await accept_embed.load_saved_transcripts(videos)
    texts, hours = [], 0.0
    for segments in loaded.values():
        texts += [c.text for c in chunk_transcript(segments)]
        hours += accept_embed.video_hours([s.end_s for s in segments])
    chunks_per_hour = len(texts) / hours
    print(f"{len(loaded)} transcripts, {hours:.1f} video-hours, {len(texts)} chunks ({chunks_per_hour:.0f} per video-hour)")

    embedder = FastEmbedder()
    embedder.embed_sync(["warm up"])
    rounds: list[dict] = []
    started = time.perf_counter()
    deadline = started + minutes * 60
    position = 0
    print("round, minutes, s-per-video-hour, cpu-steal-%")
    try:
        while time.perf_counter() < deadline:
            batch = [texts[(position + i) % len(texts)] for i in range(ROUND_CHUNKS)]
            position = (position + ROUND_CHUNKS) % len(texts)
            cpu_before, t0 = accept_embed.read_cpu_times(), time.perf_counter()
            embedder.embed_sync(batch)
            seconds = time.perf_counter() - t0
            steal = accept_embed.steal_percent(cpu_before, accept_embed.read_cpu_times())
            speed = seconds_per_video_hour(seconds, ROUND_CHUNKS, chunks_per_hour)
            rounds.append({"round": len(rounds) + 1, "elapsed_s": round(time.perf_counter() - started, 1), "round_seconds": round(seconds, 2),
                           "speed": round(speed, 1), "cpu_steal_percent": steal})
            print(f"{len(rounds)}, {rounds[-1]['elapsed_s'] / 60:.1f}, {speed:.1f}, {steal}", flush=True)
    except KeyboardInterrupt:
        print("\nstopped early; judging what was recorded")
    return rounds


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--minutes", type=float, default=40.0, help="how long to keep the CPU busy (default 40)")
    parser.add_argument("--videos", type=int, default=3, help="how many of the longest saved transcripts to use")
    parser.add_argument("--label", default="burst")
    args = parser.parse_args()

    rounds = asyncio.run(run(args.minutes, args.videos, args.label))
    summary = summarize_rounds(rounds)
    verdict = burst_verdict(summary)
    result = {"label": args.label, "finished_at": time.strftime("%Y-%m-%d %H:%M:%S %z"), "peak_memory_mb": accept_embed.peak_memory_mb(),
              "summary": summary, "verdict": verdict, "rounds": rounds}
    OUTPUT_DIR.mkdir(exist_ok=True)
    out = OUTPUT_DIR / f"accept_burst_{args.label}.json"
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(f"\nburst speed    : {summary['burst_s_per_video_hour']} s per video-hour (limit {BURST_LIMIT_S_PER_VIDEO_HOUR}) -> {'OK' if verdict['burst_ok'] else 'FAIL'}")
    print(f"sustained speed: {summary['sustained_s_per_video_hour']} s per video-hour (limit {SUSTAINED_LIMIT_S_PER_VIDEO_HOUR}) -> {'OK' if verdict['sustained_ok'] else 'FAIL'}")
    print(f"slowdown       : {summary['slowdown_ratio']}x; " + (f"the speed dropped after {summary['knee_after_minutes']} minutes" if summary["knee_round"] is not None
                                                                else "no drop found (credits did not run out in this time, or there is no throttling)"))
    print(f"peak memory    : {result['peak_memory_mb']} MB   saved to {out}")
    print("PASSED" if verdict["passed"] else "FAILED")
    return 0 if verdict["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
