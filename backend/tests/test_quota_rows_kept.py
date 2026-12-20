"""
test_quota_rows_kept.py - the rule behind: per-learner quotas are READ from the learner's own `roadmaps` and `jobs` rows, so those rows must never be deleted.

Why this file exists: in the database `jobs.roadmap_id -> roadmaps` and `jobs.user_id`/`roadmaps.user_id -> auth.users` are ON DELETE CASCADE. Deleting a roadmap would
silently delete its jobs and give the learner their daily quota back. Nothing deletes these rows today; this test keeps it that way. It fails if the code gains a
DELETE route or an SQL `delete from roadmaps|jobs`. Whoever adds "delete roadmap" must archive instead (a flag such as `archived_at`, rows kept and still counted)
or move the usage into its own table, and must add a test that the usage numbers are unchanged after the delete; only then may this test be changed.
"""
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"


def python_files():
    return [p for p in APP.rglob("*.py") if "__pycache__" not in p.parts]


def test_no_code_deletes_roadmaps_or_jobs():
    pattern = re.compile(r"delete\s+from\s+(public\.)?(roadmaps|jobs)\b", re.IGNORECASE)
    hits = [f"{p.relative_to(APP)}:{i}" for p in python_files() for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
    assert not hits, f"quota is read from roadmaps/jobs rows, which must be kept; found deletes at {hits}"


def test_there_is_no_delete_route():
    pattern = re.compile(r"@(router|app)\.delete\(|methods=\[[^\]]*DELETE", re.IGNORECASE)
    hits = [p.name for p in python_files() if pattern.search(p.read_text(encoding="utf-8"))]
    assert not hits, f"a DELETE route needs a quota-safe design first (see tests/test_quota_rows_kept.py); found in {hits}"


def test_the_guard_actually_sees_the_code():
    assert len(python_files()) > 30                                           # an empty scan would pass both tests above for the wrong reason
    assert any("delete from modules" in p.read_text(encoding="utf-8") for p in python_files())      # a delete that IS allowed is visible to the scan
