"""
measure_embedder.py - how much memory and time does the embedding model need? ( "memory gate")

Why this file exists:
- The backend may run on a small host (the smallest plan considered had 512 MB of RAM and 0.1 CPU). The ONNX
  embedding model must fit next to FastAPI + litellm. This script measures it instead of guessing.
- Each scenario runs in a fresh child process so the numbers are not polluted by earlier work:
    A  import the app (FastAPI, litellm, SQLAlchemy engine) only         -> the server's baseline
    B  A + load the model + embed one text                               -> memory after loading
    C  B + embed 200 realistic ~250-word chunks                          -> peak memory while working
  C is run with 1 thread (what a 0.1-CPU host effectively has) and with the default threads.
- Memory = Windows "working set" (the closest thing to a Linux host's RSS), read with ctypes (no extra dependency).

Run from backend/ with the venv active:  python -m scripts.measure_embedder
"""
import ctypes
import json
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

TRANSCRIPT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "supadata_native_5etgvUg0-gw.json"


class PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def memory_mb() -> dict[str, float]:
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb)
    mb = 1024 * 1024
    return {"now_mb": round(pmc.WorkingSetSize / mb), "peak_mb": round(pmc.PeakWorkingSetSize / mb)}


def sample_chunks(n: int, words_per_chunk: int = 250) -> list[str]:
    """Real English speech (the transcript fixture used by the tests, ~1,300 words) cut into overlapping chunk-sized
    pieces and repeated with a counter to reach n; ~250 words is about 90 s of speech."""
    words = " ".join(seg["text"] for seg in json.loads(TRANSCRIPT.read_text(encoding="utf-8"))["content"]).split()
    chunks = [" ".join(words[i:i + words_per_chunk]) for i in range(0, len(words) - words_per_chunk, words_per_chunk // 2)]
    return [chunks[i % len(chunks)] + f" ({i})" for i in range(n)]


def child(scenario: str, threads: int | None, batch: int | None) -> None:
    out: dict = {"scenario": scenario, "threads": threads, "batch": batch}
    t = time.perf_counter()
    import app.main  # noqa: F401  - FastAPI, litellm, SQLAlchemy engine: what the real server holds
    out["import_app_s"] = round(time.perf_counter() - t, 1)
    out["after_import"] = memory_mb()
    if scenario in ("B", "C"):
        from app.ingestion.embedder import FastEmbedder
        e = FastEmbedder(threads=threads)
        if batch:
            e.batch_size = batch
        t = time.perf_counter()
        e.embed_sync(["warm up"])
        out["load_and_first_embed_s"] = round(time.perf_counter() - t, 1)
        out["after_model_load"] = memory_mb()
    if scenario == "C":
        texts = sample_chunks(200)
        cpu0, wall0 = time.process_time(), time.perf_counter()
        vectors = e.embed_sync(texts)
        cpu, wall = time.process_time() - cpu0, time.perf_counter() - wall0
        out.update(texts=len(vectors), dims=len(vectors[0]), wall_s=round(wall, 1), cpu_s=round(cpu, 1),
                   texts_per_s=round(len(vectors) / wall, 1), after_embedding=memory_mb())
    print("RESULT " + json.dumps(out))


def run(scenario: str, threads: int | None, batch: int | None = None) -> dict:
    args = [sys.executable, "-m", "scripts.measure_embedder", "--child", scenario] + (["--threads", str(threads)] if threads else []) + (["--batch", str(batch)] if batch else [])
    done = subprocess.run(args, capture_output=True, text=True, timeout=900)
    line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT ")), None)
    if line is None:
        raise SystemExit(f"scenario {scenario} failed:\n{done.stderr[-1500:]}")
    return json.loads(line[len("RESULT "):])


if __name__ == "__main__":
    if "--child" in sys.argv:
        scenario = sys.argv[sys.argv.index("--child") + 1]
        threads = int(sys.argv[sys.argv.index("--threads") + 1]) if "--threads" in sys.argv else None
        batch = int(sys.argv[sys.argv.index("--batch") + 1]) if "--batch" in sys.argv else None
        child(scenario, threads, batch)
    else:
        results = [run("A", None), run("B", 1), run("C", 1), run("C", None), run("C", 1, batch=8)]
        for r in results:
            print(json.dumps(r))
