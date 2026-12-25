"""
test_version.py - the running server reports which code it loaded, and proof scripts refuse a stale server.
"""
import io
import json

import pytest
from fastapi.testclient import TestClient

from app import version
from scripts import server_check


def fake_git(commit="abc1234", diff=""):
    def run(*args):
        return commit + "\n" if args[0] == "rev-parse" else diff
    return run


def test_clean_tree_fingerprint_is_just_the_commit(monkeypatch):
    monkeypatch.setattr(version, "_git", fake_git())
    assert version.current_version() == {"commit": "abc1234", "dirty": False, "fingerprint": "abc1234"}


def test_uncommitted_edits_change_the_fingerprint(monkeypatch):
    monkeypatch.setattr(version, "_git", fake_git(diff="+changed line"))
    first = version.current_version()
    monkeypatch.setattr(version, "_git", fake_git(diff="+another change"))
    second = version.current_version()
    assert first["dirty"] and first["fingerprint"].startswith("abc1234+") and first["fingerprint"] != second["fingerprint"]


def test_missing_git_gives_unknown(monkeypatch):
    def broken(*args):
        raise OSError("no git")
    monkeypatch.setattr(version, "_git", broken)
    monkeypatch.delenv("STUDYGRAPH_COMMIT", raising=False)
    assert version.current_version()["fingerprint"] == "unknown"


def test_image_without_git_reports_the_commit_baked_in_at_build_time(monkeypatch):
    def broken(*args):
        raise OSError("no git")
    monkeypatch.setattr(version, "_git", broken)
    monkeypatch.setenv("STUDYGRAPH_COMMIT", "d7b5848")
    assert version.current_version() == {"commit": "d7b5848", "dirty": False, "fingerprint": "d7b5848"}


def test_the_baked_commit_never_overrides_a_working_git(monkeypatch):
    monkeypatch.setattr(version, "_git", fake_git())
    monkeypatch.setenv("STUDYGRAPH_COMMIT", "zzzzzzz")
    assert version.current_version()["commit"] == "abc1234"


def test_health_reports_the_commit_and_fingerprint():
    from app.main import app
    body = TestClient(app).get("/health").json()
    assert body["status"] == "ok" and {"commit", "dirty", "fingerprint"} <= set(body)


def serve(monkeypatch, health: dict):
    monkeypatch.setattr(server_check.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(json.dumps(health).encode()))


def test_guard_passes_when_the_server_runs_the_code_on_disk(monkeypatch):
    monkeypatch.setattr(server_check, "current_version", lambda: {"fingerprint": "abc1234"})
    serve(monkeypatch, {"status": "ok", "fingerprint": "abc1234"})
    server_check.require_fresh_server("http://x")


@pytest.mark.parametrize("health", [{"status": "ok", "fingerprint": "old0000"}, {"status": "ok"}])
def test_guard_stops_a_stale_server_or_one_without_a_fingerprint(monkeypatch, health):
    monkeypatch.setattr(server_check, "current_version", lambda: {"fingerprint": "abc1234"})
    serve(monkeypatch, health)
    with pytest.raises(SystemExit, match="STALE SERVER"):
        server_check.require_fresh_server("http://x")


def test_guard_refuses_when_git_is_unavailable(monkeypatch):
    monkeypatch.setattr(server_check, "current_version", lambda: {"fingerprint": "unknown"})
    serve(monkeypatch, {"status": "ok", "fingerprint": "unknown"})
    with pytest.raises(SystemExit, match="STALE SERVER"):
        server_check.require_fresh_server("http://x")


def test_git_output_is_read_as_utf8(monkeypatch):
    seen = {}

    def run(command, **options):
        seen.update(options)
        return version.subprocess.CompletedProcess(command, 0, "+⌨️", "")

    monkeypatch.setattr(version.subprocess, "run", run)
    assert version._git("diff") == "+⌨️" and seen["encoding"] == "utf-8"
