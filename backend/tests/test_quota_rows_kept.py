import re
from pathlib import Path

from app.db import erase_repo

APP = Path(__file__).resolve().parents[1] / "app"


def python_files():
    return [p for p in APP.rglob("*.py") if "__pycache__" not in p.parts]


def test_no_code_deletes_roadmaps_or_jobs():
    pattern = re.compile(r"delete\s+from\s+(public\.)?(roadmaps|jobs)\b", re.IGNORECASE)
    hits = [f"{p.relative_to(APP)}:{i}" for p in python_files() for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
    assert not hits, f"quota is read from roadmaps/jobs rows, which must be kept; found deletes at {hits}"


def test_the_only_delete_routes_are_the_two_that_keep_the_rows():
    pattern = re.compile(r"@(?:router|app)\.delete\(\s*\"([^\"]*)\"", re.IGNORECASE)
    routes = [(p.name, path) for p in python_files() for path in pattern.findall(p.read_text(encoding="utf-8"))]
    assert sorted(routes) == [("my_data.py", "/me/data"), ("my_data.py", "/roadmaps/{roadmap_id}/content")], "a new DELETE route needs a quota-safe design"
    assert not [p.name for p in python_files() if re.search(r"methods=\[[^\]]*DELETE", p.read_text(encoding="utf-8"))]


def test_the_tables_delete_removes_rows_from_do_not_include_the_two_that_are_counted():
    assert not {"roadmaps", "jobs"} & set(erase_repo.ROADMAP_TABLES + erase_repo.PERSON_TABLES + erase_repo.NAMED_CACHE_TABLES)


def test_the_guard_actually_sees_the_code():
    assert len(python_files()) > 30
    assert any("delete from modules" in p.read_text(encoding="utf-8") for p in python_files())
