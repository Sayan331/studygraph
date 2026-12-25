"""
version.py - which code a running server was started from (git commit, plus a fingerprint of uncommitted edits).

Why this file exists: on 19 Dec a second server silently failed to start (port already taken) and a live run was served by OLD
code. /health now reports this fingerprint, and the proof scripts compare it with the code on disk before they run.
It is computed once, when the server starts, so it describes the code that is actually loaded, not the code on disk now.
Only `git` is used; if git is unavailable the commit is "unknown" and scripts refuse to trust it.
The one exception is the Docker image: it has no git, so the build writes the commit into STUDYGRAPH_COMMIT and that value is
reported instead (an image holds exactly the committed code, so it is never "dirty").
"""
import hashlib
import os
import subprocess
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WATCHED = ["backend/app", "backend/config"]            # code and config that change behaviour


def _git(*args: str) -> str:
    # git writes UTF-8. Without saying so, Windows reads it as cp1252, and one emoji in an uncommitted edit crashes the server at startup.
    result = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return result.stdout


def current_version() -> dict[str, str | bool]:
    """Compute the version of the code on disk right now (used at startup and by the scripts)."""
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
    """The version when this process first asked: i.e. at startup (main.py calls it at import time)."""
    return current_version()
