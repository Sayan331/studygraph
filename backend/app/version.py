"""Compute the version of the running code."""
import hashlib
import os
import subprocess
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WATCHED = ["backend/app", "backend/config"]


def _git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return result.stdout


def current_version() -> dict[str, str | bool]:
    try:
        commit = _git("rev-parse", "--short", "HEAD").strip()
        diff = _git("diff", "HEAD", "--", *WATCHED)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        baked = os.environ.get("STUDYGRAPH_COMMIT", "").strip()
        if baked:
            return {"commit": baked, "dirty": False, "fingerprint": baked}
        return {"commit": "unknown", "dirty": True, "fingerprint": "unknown"}
    dirty = bool(diff.strip())
    fingerprint = commit + (f"+{hashlib.sha1(diff.encode()).hexdigest()[:8]}" if dirty else "")
    return {"commit": commit, "dirty": dirty, "fingerprint": fingerprint}


@lru_cache
def started_version() -> dict[str, str | bool]:
    return current_version()
